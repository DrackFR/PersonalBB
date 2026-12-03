"""FEDS lexicon: a transparent hawkish/dovish reader for Federal Reserve communication (pure, stdlib only).

Two kinds of rules, matched on the lower-cased sentence:

1. Phrases (PHRASES): explicit wording with a fixed side and weight — policy-rate moves and guidance ("raise the
   target range", "further easing", "premature to cut"), balance-sheet steps ("reducing its holdings", "slow the pace
   of runoff"), risk statements ("upside risks to inflation", "downside risks to employment") and a few others.
2. Topic × direction pairs (SUBJECTS × UP / DOWN): a subject (inflation, price pressures, unemployment, job gains,
   wage growth, economic activity, consumer spending…) and a direction word near it in the same clause ("inflation
   remains elevated", "rising unemployment", "job gains have slowed"). The subject decides what "up" means: up is
   hawkish for inflation, labour demand and growth, and dovish for unemployment and slack. A direction word may sit
   up to AFTER words after the subject or BEFORE words before it; a subject takes the nearest one, plus a second one
   after a contrast word ("has eased but remains elevated").

Modifiers: a negation in the NEG_WINDOW words before a cue (or between a subject and its direction word) flips the
side ("has not come down", "no longer elevated", "lack of further progress", "has yet to ease"), except inside a goal
("make sure expectations do not become unanchored", "ensure price pressures do not intensify": PREVENT) and for
"not sufficiently restrictive" (NO_FLIP); an intensifier next to the cue weighs ×1.5 ("significantly", "well above",
"rose sharply"), a softener ×0.5 ("somewhat", "slightly", "a bit"). Where phrases overlap the longest counts; a pair
never reuses the words of a phrase, and a direction word right before another subject belongs to that subject
("…, solid consumer spending").

Scores: sentence and document score = (hawk − dove) / (hawk + dove), from −1 (only dovish cues) to +1 (only hawkish
cues), None when nothing matched; net per 1,000 words = (hawk − dove) × 1000 / words. Every match is returned (text,
offsets in the sentence, side, weight, topic, rule, negated, intensity), so the reader sees why a sentence scored.
It is a dictionary method, not a language model: it reads wording, not intent, and it can misread irony, quotes of
other people's views and hypotheticals."""

import re
from bisect import bisect_left

VERSION = "feds-lex-2"
HAWK, DOVE = "hawk", "dove"
TOPICS = {
    "policy": ["Juros (política)", "Policy rate"],
    "inflation": ["Inflação", "Inflation"],
    "labor": ["Mercado de trabalho", "Labour market"],
    "growth": ["Atividade", "Growth"],
    "balance_sheet": ["Balanço", "Balance sheet"],
}
AFTER, BEFORE = 6, 3          # words between a subject and its direction word (after it / before it)
NEG_WINDOW = 4                # words before a cue searched for a negation
AMPLIFY, SOFTEN = 1.5, 0.5
PREVENT_WINDOW = 8            # words before a negation searched for a goal verb ("ensure", "make sure", "prevent")

_V_UP = (r"raise|raises|raised|raising|increase|increases|increased|increasing|lift|lifts|lifted|lifting|hike|hikes|hiked|"
         r"hiking|tighten|tightened|tightening|firm|firmed|firming")
_V_DOWN = (r"lower|lowers|lowered|lowering|reduce|reduces|reduced|reducing|cut|cuts|cutting|trim|trims|trimmed|trimming|"
           r"ease|eased|easing")
_OBJ_DET = r"(?:the |its |our |their )(?:target range(?: for the federal funds rate)?|federal funds rate|policy rate|(?:policy |interest )?rates)"
_OBJ_BARE = r"(?:policy |interest )?rates"

# (rule id, topic, side, weight, pattern). Patterns are matched on the lower-cased sentence with word boundaries.
PHRASES = [
    # ---- policy rate: hawkish
    ("rate_up", "policy", HAWK, 2.0, rf"(?:{_V_UP}) (?:{_OBJ_DET}|{_OBJ_BARE})"),
    ("firming_more", "policy", HAWK, 2.0, r"(?:additional|further|more|extended) (?:policy )?(?:firming|tightening|rate (?:increases|hikes))"
                                         r"|(?:ongoing|further|future|additional) increases in the target range"),
    ("tightening_policy", "policy", HAWK, 1.5, r"(?:tighten|tightens|tightened|tightening|firm|firming) (?:of |in )?(?:monetary )?policy|policy (?:firming|tightening)"),
    ("rate_hikes", "policy", HAWK, 1.5, r"(?<!unemployment )(?<!participation )(?<!mortgage )rate (?:increases|increase|hikes|hike)"),
    ("restrictive_suff", "policy", HAWK, 1.5, r"(?:sufficiently|adequately|appropriately) restrictive"),  # "not sufficiently restrictive" stays hawkish
    ("restrictive_more", "policy", HAWK, 1.5, r"(?:more|very|quite|meaningfully|further|significantly|clearly) restrictive"),
    ("restrictive", "policy", HAWK, 1.0, r"restrictive (?:stance|policy|level|levels|territory|setting|monetary policy)"),
    ("restrictive_keep", "policy", HAWK, 1.5, r"(?:maintain|maintains|maintaining|keep|keeps|keeping|remain|remains|remaining|stay|stays|staying|hold|holding) (?:monetary )?(?:policy |the policy stance |the stance of (?:monetary )?policy |rates )?(?:(?!overly |too |excessively |unduly )\w+ )?restrictive"),
    ("higher_longer", "policy", HAWK, 2.0, r"higher for longer|(?:remain|stay|keep \w+) (?:at )?(?:elevated|high|restrictive) levels? for (?:longer|some time|an extended period)"),
    ("premature_ease", "policy", HAWK, 2.0, r"(?:premature|too early|not (?:yet )?(?:be )?appropriate|in no hurry|not in a hurry|no rush) to (?:cut|ease|lower|reduce)"
                                           r"|(?:not|no longer) (?:expect|expects|anticipate|anticipates|see|sees|think|thinks)\b(?:\s+\w+){0,5}\s+(?:be )?appropriate to (?:cut|ease|lower|reduce)"
                                           r"|rate (?:cuts|reductions) (?:would be|will be|are|is) premature"),
    ("remove_accommodation", "policy", HAWK, 1.5, r"(?:remov\w*|withdraw\w*|reduc\w*) (?:of |the |some )?(?:policy |monetary )?(?:policy )?accommodation|less accommodative"),
    ("ready_tighten", "policy", HAWK, 1.0, r"(?:prepared|ready|willing) to (?:tighten|raise|firm|act (?:forcefully|aggressively))"),
    ("forceful", "policy", HAWK, 1.0, r"(?:act|acting|acted|respond|responding|responded|move|moving|moved) (?:forcefully|aggressively|decisively) "
                                     r"(?:to (?:bring (?:down )?|return |restore |combat |fight |contain )|against )(?:inflation|price stability)|keep at it until"),
    # ---- policy rate: dovish
    ("rate_down", "policy", DOVE, 2.0, rf"(?:{_V_DOWN}) {_OBJ_DET}|(?:lowered|lowering|reduce|reduced|reducing|cut|cutting|trim|trimming|eased|easing) {_OBJ_BARE}"),
    ("easing_more", "policy", DOVE, 2.0, r"(?:additional|further|more) (?:policy )?(?:easing|accommodation|rate (?:cuts|reductions))"),
    ("easing_policy", "policy", DOVE, 1.5, r"(?:ease|eases|eased|easing|loosen|loosens|loosened|loosening) (?:of |in )?(?:monetary )?policy|policy (?:easing|eased|loosening)"),
    ("rate_cuts", "policy", DOVE, 1.5, r"(?<!tax )rate (?:cuts|cut|reductions|reduction)|cuts? in (?:the )?(?:policy |interest |federal funds )?rates?"),
    ("less_restrictive", "policy", DOVE, 1.5, r"less restrictive(?! (?:regulat|rules?|requirements?|standards?|capital|supervis|lending|credit|financial|guidance on))"
                                            r"|(?:toward|towards|closer to) (?:a |the |its )?(?:more )?neutral(?: level| stance| setting| rate| policy)?"),
    ("too_restrictive", "policy", DOVE, 1.5, r"(?:overly|too|excessively|unduly) restrictive"),
    ("too_accommodative", "policy", HAWK, 1.5, r"(?:too|overly|excessively|very|highly) accommodative"),
    ("accommodative", "policy", DOVE, 1.0, r"accommodative|accommodation"),
    ("patient", "policy", DOVE, 1.0, r"patient|patience"),
    ("end_hikes", "policy", DOVE, 1.5, r"(?:pause|pausing|paused|halt|halted|end|ending|ended|conclude|concluded|stop|stopping|stopped) (?:the |our |its )?(?:rate (?:hikes|increases)|tightening(?: cycle)?|policy firming)"),
    ("ready_ease", "policy", DOVE, 1.0, r"(?:prepared|ready|willing) to (?:ease|cut|lower|provide (?:additional |further )?accommodation)"),
    # ---- inflation
    ("infl_upside_risk", "inflation", HAWK, 2.0, r"(?:upside|upward) risks? (?:to|for) (?:the )?(?:inflation|price)"),
    ("infl_unanchored", "inflation", HAWK, 1.5, r"unanchor\w*|de-?anchor\w*"),
    ("infl_spiral", "inflation", HAWK, 1.5, r"wage-price spiral|second[- ]round effects?"),
    ("infl_far_goal", "inflation", HAWK, 1.0, r"(?:far|well|still|persistently) (?:from|above) (?:our |the |its |the committee's |the fomc's )?(?:2 percent |two percent |longer-run )?(?:inflation )?(?:goal|target|objective)"),
    ("infl_downside_risk", "inflation", DOVE, 1.0, r"downside risks? (?:to|for) (?:the )?(?:inflation|price)"),
    ("disinflation", "inflation", DOVE, 1.5, r"disinflation\w*"),
    ("infl_progress_stalled", "inflation", HAWK, 1.5, r"progress (?:on|toward|towards|to) (?:(?:our|the|its|[a-z]+'s) ){0,2}(?:2 percent|two percent|inflation|price stability)"
                                                    r"(?: goal| objective| target)? (?:has |had |have )?(?:stalled|faltered|reversed|slowed|been uneven|been limited)"
                                                    r"|(?:stalled|uneven|limited) progress"),
    ("infl_progress", "inflation", DOVE, 1.0, r"progress (?:toward|towards|to|on|in (?:bringing|returning)) (?:(?:our|the|its|[a-z]+'s) ){0,2}(?:2 percent|two percent|inflation|price stability)"),
    # ---- labour
    ("labor_shortage", "labor", HAWK, 1.0, r"(?:worker|labor) shortages?|demand for (?:labor|workers) (?:\w+ ){0,2}(?:exceed\w*|outstrip\w*|outpac\w*)"),
    ("employment_downside", "labor", DOVE, 2.0, r"downside risks? (?:to|for) (?:employment|the labor market|maximum employment|economic activity|growth|the outlook|the economy|the economic outlook)"),
    ("employment_risks_up", "labor", DOVE, 1.5, r"risks? to employment (?:have |has )?(?:risen|rose|increased|grown|moved up)"),
    # ---- growth
    ("overheating", "growth", HAWK, 1.0, r"overheat\w*"),
    ("recession", "growth", DOVE, 0.5, r"recessions?|recessionary|downturn|slowdown"),
    # ---- balance sheet
    ("bs_reduce", "balance_sheet", HAWK, 1.0, r"(?:reduc\w*|shrink\w*|decreas\w*|runoff of|run off) (?:in |of )?(?:the size of )?(?:its |our |the |federal reserve )?(?:aggregate )?(?:securities )?(?:holdings|balance sheet)"),
    ("bs_runoff", "balance_sheet", HAWK, 1.0, r"(?:balance[- ]sheet|securities) (?:runoff|reduction|normalization|shrinkage)|quantitative tightening"),
    ("taper", "balance_sheet", HAWK, 1.0, r"taper\w* (?:of |the pace of |its |our )?(?:net )?(?:asset |securities |treasury )?purchases|(?:reduce|reducing|slow|slowing) the (?:monthly )?pace of (?:its |our )?(?:net )?(?:asset|securities|treasury) purchases"),
    ("bs_slow_runoff", "balance_sheet", DOVE, 1.0, r"(?:slow|slows|slowing|slowed|reduce|reducing|reduced) the (?:monthly )?pace of (?:(?:balance[- ]sheet|securities) )?(?:decline|runoff|reduction)|(?:end|ending|ended|conclude|concluding|concluded|stop|stopping|halt|halting) (?:the |its )?(?:balance[- ]sheet )?(?:runoff|reduction (?:of|in) (?:its )?(?:aggregate )?securities holdings|quantitative tightening)"),
    ("asset_purchases", "balance_sheet", DOVE, 1.0, r"(?:increase|increasing|expand|expanding|continue|continuing) (?:its |our )?(?:holdings|asset purchases|securities purchases|balance sheet)|quantitative easing|large-scale asset purchases"),
]

# (pattern, topic, side when the direction is up). topic None: a noun that contains a subject word but is not one
# ("productivity growth", "asset prices", "maximum employment"); it is matched first so the word is not reused.
SUBJECTS = [
    (r"(?:productivity|money|debt|credit|deposit|loan|population|potential|trend|revenue|earnings|profit|profits|sales|income|"
     r"dividend|balance sheet|reserve|reserves) growth|(?:asset|equity|stock|bond|house|home|housing|land|"
     r"real estate|commercial real estate) prices|prices of (?:risky )?assets|price stability|maximum employment|full employment|"
     r"inflation (?:goal|target|objective)|labor force participation|participation rate|uncertainty|interest rates?|mortgage rates?|"
     r"policy rates?|federal funds rate|target range", None, None),
    (r"(?:longer-term |long-term |shorter-term |short-term |near-term )?inflation expectations|(?:core |headline |total |overall |pce |cpi |"
     r"goods |services |housing services |shelter |wage |price )?inflation|inflationary pressures?|price pressures?|cost pressures?|"
     r"(?:consumer|core|goods|services|energy|food|import|producer|commodity|gasoline|oil|retail) prices|prices|price increases|"
     r"(?:the )?(?:overall |headline |core )?(?:pce |consumer |producer )?price (?:index|indexes|level)|"
     r"shelter costs?|rents?", "inflation", HAWK),
    (r"labor markets?(?: conditions)?|labor demand|demand for (?:labor|workers)|job gains|job growth|job creation|payroll (?:gains|growth|employment)|"
     r"payrolls|hiring|employment(?: growth| gains)?|(?:nominal )?wage growth|wages|wage gains|compensation growth|labor costs|"
     r"job openings|vacancies", "labor", HAWK),
    (r"(?:the )?unemployment(?: rate)?|jobless claims|initial claims|layoffs|job losses|slack|underemployment", "labor", DOVE),
    (r"economic activity|economic growth|(?:real )?gdp(?: growth)?|growth|output|(?:consumer|household|business|government) spending|spending|"
     r"consumption|aggregate demand|(?:domestic |final |consumer )?demand|business investment|investment|the economy|economic expansion|"
     r"retail sales|manufacturing|housing activity|industrial production|activity", "growth", HAWK),
]
UP = (r"elevated|high|higher|highest|rising|rise|rises|rose|risen|increas(?:e|ed|es|ing)|accelerat\w*|re-?accelerat\w*|"
      r"pick(?:ed|s|ing)? up|mov(?:ed|e|es|ing) up|edg(?:ed|es|ing) up|tick(?:ed|s)? up|firm(?:ed|ing|er)?|strong|stronger|"
      r"strength(?:ened|ening)?|robust|solid|persistent(?:ly)?|sticky|stubborn(?:ly)?|resilient|tight|tighter|tightness|"
      r"tighten(?:ed|ing)?|hot|hotter|overheated|surg(?:e|ed|es|ing)|jump(?:ed|s)?|climb(?:ed|ing|s)?|above|upward|upside|"
      r"boost(?:ed|s)?|expand(?:ed|ing|s)?|brisk|healthy|buoyant|vigorous|intensif\w*|broaden(?:ed|ing|s)?|broad-based|"
      r"outpac\w*|exceed\w*")
DOWN = (r"low|lower|lowest|declin(?:e|ed|es|ing)|decreas(?:e|ed|es|ing)|fall(?:s|ing|en)?|fell|drop(?:ped|ping|s)?|"
        r"eas(?:e|ed|es|ing)|moderat(?:e|ed|es|ing|ion)|slow(?:ed|ing|er|s)?|soft(?:er|ened|ening|ness|ens)?|cool(?:ed|ing|er|s)?|"
        r"weak(?:er|ened|ening|ness|ens)?|subdued|muted|reced(?:e|ed|es|ing)|diminish(?:ed|es|ing)?|dissipat\w*|"
        r"retreat(?:ed|ing|s)?|contract(?:ed|ing|ion|s)?|loosen(?:ed|ing|s)?|sluggish|below|downward|downside|"
        r"(?:come|came|coming|comes) down|edg(?:ed|es|ing) down|tick(?:ed|s)? down|mov(?:ed|e|es|ing) down|deteriorat\w*|"
        r"abat(?:e|ed|es|ing)|wan(?:e|ed|es|ing)|fad(?:e|ed|es|ing)|stall(?:ed|ing|s)?|disinflat\w*|normaliz\w*|rebalanc\w*")
PREVENT = {"ensure", "ensuring", "ensures", "sure", "prevent", "preventing", "prevents", "avoid", "avoiding", "avoids"}
NO_FLIP = {"restrictive_suff"}  # negating "sufficiently restrictive" asks for more restraint, it is not dovish
NEGATORS = {"not", "no", "never", "without", "nor", "neither", "cannot", "hardly", "barely", "unlikely", "lack", "absence",
            "less", "little", "fail", "failed", "fails", "failing"}
AMPLIFIERS = {"very", "highly", "significantly", "substantially", "considerably", "sharply", "markedly", "notably", "much", "far",
              "well", "strongly", "rapidly", "extremely", "severely", "unusually", "particularly", "especially", "deeply", "too",
              "increasingly", "materially", "meaningfully", "greatly", "quickly", "steeply", "dramatically"}
SOFTENERS = {"somewhat", "slightly", "modestly", "mildly", "marginally", "gradually", "partly", "partially", "relatively", "fairly",
             "moderately", "only", "bit", "little", "a-bit", "a-little"}
CONTRAST = {"but", "yet", "although", "though", "while", "whereas", "still"}
# a negator that is part of an emphatic collocation does not negate the cue: "no doubt", "little doubt", "no question",
# "not only", "will not hesitate", "would not rule out"
EMPHATIC_NEXT = {"doubt", "doubts", "question", "only", "hesitate", "hesitating", "hesitated"}
EMPHATIC_NEXT2 = {("rule", "out"), ("ruling", "out"), ("ruled", "out"), ("rules", "out")}
_HARD_STOP = re.compile(r"[;:()—\[\]]")
_SOFT_STOP = re.compile(r"[,;:()—\[\]]")
# a comma that opens a new clause (", and higher tariffs", ", reflecting …") or a direction word right after a comma
# (", higher food and energy prices"): the first direction word after a subject is not looked for past it
_NEW_CLAUSE = re.compile(r",\s*(?:(?:and|but|while|whereas|as|which|reflecting|with)\b|$)")
# an aside closed before the direction word ("Job gains, as reported by the BLS, have slowed") is not a new clause:
# it is cut out before _NEW_CLAUSE looks
_APPOSITIVE = re.compile(r",\s*(?:as|which|while|whereas|with)\b[^,]*,")

_WORD = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_PHRASES = [(rid, topic, side, w, re.compile(rf"\b(?:{p})\b")) for rid, topic, side, w, p in PHRASES]
_SUBJECTS = [(re.compile(rf"\b(?:{p})\b"), topic, side) for p, topic, side in SUBJECTS]
_UP = re.compile(rf"\b(?:{UP})\b")
_DOWN = re.compile(rf"\b(?:{DOWN})\b")
_ABBREV = re.compile(r"\b(?:U\.S|U\.K|e\.g|i\.e|Mr|Mrs|Ms|Dr|St|Jr|Sr|No|vs|Inc|Co|Corp|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec|"
                     r"p\.m|a\.m|Ph\.D|D\.C|Fig|Gov|Pres|Rev)\.", re.I)
_SPLIT = re.compile(r"""(?:(?<=[.!?])|(?<=[.!?]["')]))\s+(?=["'(]?[A-Z0-9])""")


# ------------------------------------------------------------------ text helpers

def normalise(text: str) -> str:
    """Curly quotes, dashes and odd spaces made plain, whitespace collapsed (offsets of matches refer to this text)."""
    t = (text or "").translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x00A0: " ", 0x2009: " ",
                                0x200B: "", 0x202F: " ", 0x2012: "-", 0x2212: "-"})
    return re.sub(r"\s+", " ", t).strip()


def split_sentences(text: str) -> list[str]:
    """Sentences of one paragraph; common abbreviations (U.S., Mr., Sept.) do not end a sentence."""
    t = normalise(text)
    if not t:
        return []
    guarded = _ABBREV.sub(lambda m: m.group(0).replace(".", "\x00"), t)
    return [s.replace("\x00", ".").strip() for s in _SPLIT.split(guarded) if s.strip()]


def _lower(s: str) -> str:
    """Lower case without changing the length (so offsets stay valid)."""
    low = s.lower()
    return low if len(low) == len(s) else "".join(c.lower() if len(c.lower()) == 1 else c for c in s)


def _tokens(low: str) -> list[tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(low)]


def word_count(text: str) -> int:
    return len(_WORD.findall(_lower(text or "")))


# ------------------------------------------------------------------ matching

class _Sentence:
    def __init__(self, text: str):
        self.text = text
        self.low = _lower(text)
        self.toks = _tokens(self.low)
        self.starts = [t[1] for t in self.toks]
        self.ends = {t[2] for t in self.toks}
        self.start_set = set(self.starts)

    def whole(self, a: int, b: int) -> bool:
        """True when a..b starts and ends on word edges ("high" inside "high-tech" is not a word)."""
        return a in self.start_set and b in self.ends

    def tok_of(self, pos: int) -> int:
        """Index of the token containing pos (or the last one starting before it)."""
        i = bisect_left(self.starts, pos)
        if i < len(self.starts) and self.starts[i] == pos:
            return i
        return max(0, i - 1)

    def clause_break(self, a: int, b: int) -> bool:
        """True when the text between char offsets a and b crosses ; : — ( ) [ ]."""
        return bool(_HARD_STOP.search(self.low[a:b])) if b > a else False


def _window(s: _Sentence, first_tok: int, floor_tok: int) -> list[int]:
    """Up to NEG_WINDOW token indexes right before first_tok, not before floor_tok, not across , ; : — ( )."""
    out, i = [], first_tok - 1
    while i >= max(floor_tok, first_tok - NEG_WINDOW):
        nxt = s.toks[i + 1][1] if i + 1 < len(s.toks) else len(s.low)
        if _SOFT_STOP.search(s.low[s.toks[i][2]:nxt]):
            break
        out.append(i)
        i -= 1
    return out


def _negations(s: _Sentence, idx) -> list[int]:
    """Token indexes among idx that negate: "a little" is a softener, "no longer" one negation, "has yet to" one;
    an emphatic collocation ("no doubt", "not only", "not hesitate", "not rule out": EMPHATIC_NEXT*) is not one."""
    out = []
    for i in sorted(set(idx)):
        w = s.toks[i][0]
        if w == "little" and i > 0 and s.toks[i - 1][0] == "a":
            continue
        nxt = s.toks[i + 1][0] if i + 1 < len(s.toks) else ""
        if nxt in EMPHATIC_NEXT or (nxt, s.toks[i + 2][0] if i + 2 < len(s.toks) else "") in EMPHATIC_NEXT2:
            continue
        if w in NEGATORS or w.endswith("n't") or (w == "yet" and i + 1 < len(s.toks) and s.toks[i + 1][0] == "to"):
            out.append(i)
    return out


def _prevented(s: _Sentence, idx) -> bool:
    """A negation inside a goal ("make sure expectations do not become unanchored", "ensure inflation does not rise",
    "avoid ... not") states what policy guards against: the cue keeps its side."""
    idx = sorted(set(idx))
    if not idx:
        return False
    lo = idx[0]
    look = range(max(0, lo - PREVENT_WINDOW), lo)
    for i in reversed(look):
        nxt = s.toks[i + 1][1] if i + 1 < len(s.toks) else len(s.low)
        if _SOFT_STOP.search(s.low[s.toks[i][2]:nxt]):
            break
        if s.toks[i][0] in PREVENT:
            return True
    return False


def _flips(s: _Sentence, idx) -> bool:
    """An odd number of negations among the tokens idx, not inside a goal clause (_prevented)."""
    negs = _negations(s, idx)
    return len(negs) % 2 == 1 and not _prevented(s, negs)


def _negated(s: _Sentence, first_tok: int, floor_tok: int = 0) -> bool:
    """Negation in the NEG_WINDOW words right before the cue."""
    return _flips(s, _window(s, first_tok, floor_tok))


def _intensity(s: _Sentence, cue_first: int, cue_last: int) -> tuple[float, str | None]:
    """Multiplier from the word right before the cue (or "a bit"/"a little"), else right after it."""
    cands = []
    if cue_first >= 1:
        w = s.toks[cue_first - 1][0]
        if cue_first >= 2 and s.toks[cue_first - 2][0] == "a" and w in ("bit", "little"):
            w = "a-" + w
        cands.append(w)
    if cue_last + 1 < len(s.toks):
        cands.append(s.toks[cue_last + 1][0])
    for w in cands:
        if w in AMPLIFIERS:
            return AMPLIFY, w
        if w in SOFTENERS:
            return SOFTEN, w.replace("a-", "a ")
    return 1.0, None


def _flip(side: str) -> str:
    return DOVE if side == HAWK else HAWK


def _overlaps(a: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(a[0] < e and s < a[1] for s, e in spans)


def _phrase_matches(s: _Sentence) -> list[dict]:
    found = []
    for rid, topic, side, w, rx in _PHRASES:
        for m in rx.finditer(s.low):
            found.append((m.start(), m.end(), rid, topic, side, w))
    found.sort(key=lambda x: (-(x[1] - x[0]), x[0]))
    kept, spans = [], []
    for st, en, rid, topic, side, w in found:
        if _overlaps((st, en), spans):
            continue
        spans.append((st, en))
        t0, t1 = s.tok_of(st), s.tok_of(en - 1)
        neg = _negated(s, t0, 0) and rid not in NO_FLIP
        mult, mod = _intensity(s, t0, t1)
        kept.append({"start": st, "end": en, "text": s.text[st:en], "polarity": _flip(side) if neg else side,
                     "weight": round(w * mult, 3), "base": w, "topic": topic, "rule": rid, "negated": neg,
                     "intensity": mult, "modifier": mod, "kind": "phrase"})
    return kept


def _subject_spans(s: _Sentence, blocked: list[tuple[int, int]]) -> list[tuple[int, int, str | None, str | None]]:
    found = []
    for prio, (rx, topic, side) in enumerate(_SUBJECTS):
        for m in rx.finditer(s.low):
            if s.whole(m.start(), m.end()):
                found.append((m.start(), m.end(), topic, side, prio))
    # longest first; on a tie the earlier list entry (the ignore list comes first)
    found.sort(key=lambda x: (-(x[1] - x[0]), x[4], x[0]))
    kept, spans = [], list(blocked)
    for st, en, topic, side, _ in found:
        if _overlaps((st, en), spans):
            continue
        spans.append((st, en))
        kept.append((st, en, topic, side))
    return sorted(kept)


def _directions(s: _Sentence, blocked: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    out = []
    for rx, d in ((_UP, "up"), (_DOWN, "down")):
        for m in rx.finditer(s.low):
            if s.whole(m.start(), m.end()) and not _overlaps((m.start(), m.end()), blocked):
                out.append((m.start(), m.end(), d))
    out.sort()
    # a shorter word inside a longer one ("down" in "come down") is dropped
    kept = []
    for st, en, d in sorted(out, key=lambda x: -(x[1] - x[0])):
        if not _overlaps((st, en), [(a, b) for a, b, _ in kept]):
            kept.append((st, en, d))
    return sorted(kept)


def _pair_matches(s: _Sentence, phrase_spans: list[tuple[int, int]]) -> list[dict]:
    subjects = _subject_spans(s, phrase_spans)
    if not any(topic for _, _, topic, _ in subjects):
        return []
    dirs = _directions(s, phrase_spans + [(a, b) for a, b, _, _ in subjects])
    if not dirs:
        return []
    toks = [(s.tok_of(a), s.tok_of(b - 1)) for a, b, _, _ in subjects]
    used: set[int] = set()
    out = []
    for k, (a, b, topic, up_side) in enumerate(subjects):
        if topic is None:
            continue
        sa, sb = toks[k]
        picks = []                       # (dir start, dir end, up|down, token indexes to search for a negation)
        last = sb
        for da, db, d in dirs:           # after the subject: the nearest direction, and one more after a contrast word
            if da < b:
                continue
            ta, tb = s.tok_of(da), s.tok_of(db - 1)
            if ta - sb - 1 > AFTER + (4 if picks else 0) or s.clause_break(b, da):
                break
            if not picks and _NEW_CLAUSE.search(_APPOSITIVE.sub(" ", s.low[b:da])):
                break                    # "…remained at 4.1 percent, and higher tariffs…": the word is in the next clause
            if any(b <= p0 and p1 <= da for p0, p1 in phrase_spans):
                break                    # a phrase in between already said what the subject does
            if any(x0 == tb + 1 for j, (x0, _) in enumerate(toks) if j != k):
                break                    # "…, solid consumer spending": the word belongs to the next subject
            between = range(last + 1, ta)
            others = [j for j, (x0, _) in enumerate(toks) if last < x0 < ta]
            if others:
                words = {s.toks[i][0] for i in between}
                coordinated = not picks and words & {"and", "or"} and all(subjects[j][2] is not None for j in others)
                if not coordinated:      # "growth and inflation have moderated" shares the verb; anything else stops
                    break
            if picks:                    # "has eased over the past year but remains elevated"
                if any(s.toks[i][0] in CONTRAST for i in between):
                    picks.append((da, db, d, list(between)))
                    break
                continue
            picks.append((da, db, d, [*between, *_window(s, sa, 0)]))
            last = tb
        if not picks:                    # before the subject: "rising unemployment", "strong job gains"
            for da, db, d in reversed(dirs):
                if db > a or da in used:
                    continue
                td = s.tok_of(db - 1)
                if sa - td > BEFORE or s.clause_break(db, a) or any(td < x0 < sa for x0, _ in toks):
                    break
                if any(db <= p0 and p1 <= a for p0, p1 in phrase_spans):
                    break
                picks.append((da, db, d, _window(s, s.tok_of(da), 0)))
                break
        for da, db, d, neg_idx in picks:
            used.add(da)
            side = up_side if d == "up" else _flip(up_side)
            td0, td1 = s.tok_of(da), s.tok_of(db - 1)
            neg = _flips(s, neg_idx)
            mult, mod = _intensity(s, td0, td1)
            st, en = min(a, da), max(b, db)
            out.append({"start": st, "end": en, "text": s.text[st:en], "polarity": _flip(side) if neg else side,
                        "weight": round(1.0 * mult, 3), "base": 1.0, "topic": topic, "rule": f"{topic}:{d}",
                        "negated": neg, "intensity": mult, "modifier": mod, "kind": "pair",
                        "subject": s.text[a:b], "cue": s.text[da:db]})
    return out


def score_sentence(text: str) -> dict:
    """{text, hawk, dove, score, matches[]} for one sentence (text normalised first; offsets refer to it)."""
    s = _Sentence(normalise(text))
    phrases = _phrase_matches(s)
    pairs = _pair_matches(s, [(m["start"], m["end"]) for m in phrases])
    matches = sorted(phrases + pairs, key=lambda m: m["start"])
    hawk = sum(m["weight"] for m in matches if m["polarity"] == HAWK)
    dove = sum(m["weight"] for m in matches if m["polarity"] == DOVE)
    return {"text": s.text, "hawk": round(hawk, 3), "dove": round(dove, 3), "score": ratio(hawk, dove), "matches": matches}


def ratio(hawk: float, dove: float) -> float | None:
    tot = hawk + dove
    return round((hawk - dove) / tot, 4) if tot > 0 else None


# ------------------------------------------------------------------ documents

def score_blocks(blocks: list[dict], top: int = 8) -> dict:
    """Score a document given as paragraphs [{"text", "h"}] (headings, h=True, are listed but neither scored nor
    counted as words). Returns {sentences: [{i, text, h, hawk, dove, score, matches}], hawk, dove, score, words,
    net_per_1000, hits, topics: {topic: {hawk, dove, score}}, top_phrases: [{text, polarity, weight, n}]}."""
    sentences, hawk, dove, words, hits = [], 0.0, 0.0, 0, 0
    topics = {k: [0.0, 0.0] for k in TOPICS}
    agg: dict[tuple[str, str], list] = {}
    for b in blocks or []:
        if b.get("h"):
            t = normalise(b.get("text") or "")
            if t:
                sentences.append({"i": len(sentences), "text": t, "h": True, "hawk": 0.0, "dove": 0.0, "score": None, "matches": []})
            continue
        for sent in split_sentences(b.get("text") or ""):
            r = score_sentence(sent)
            words += word_count(r["text"])
            hawk += r["hawk"]
            dove += r["dove"]
            hits += len(r["matches"])
            for m in r["matches"]:
                topics[m["topic"]][0 if m["polarity"] == HAWK else 1] += m["weight"]
                key = (re.sub(r"\s+", " ", m["text"].lower()), m["polarity"])
                a = agg.setdefault(key, [0.0, 0])
                a[0] += m["weight"]
                a[1] += 1
            sentences.append({"i": len(sentences), **r, "h": False})
    tops = sorted(agg.items(), key=lambda kv: (-kv[1][0], kv[0]))[:top]
    return {
        "sentences": sentences, "hawk": round(hawk, 3), "dove": round(dove, 3), "score": ratio(hawk, dove), "words": words,
        "net_per_1000": round((hawk - dove) * 1000 / words, 3) if words else None, "hits": hits,
        "topics": {k: {"hawk": round(h, 3), "dove": round(d, 3), "score": ratio(h, d)} for k, (h, d) in topics.items()},
        "top_phrases": [{"text": t, "polarity": p, "weight": round(w, 3), "n": n} for (t, p), (w, n) in tops],
    }


def score_text(text: str, top: int = 8) -> dict:
    """score_blocks for plain text (one paragraph per line)."""
    return score_blocks([{"text": line, "h": False} for line in (text or "").splitlines() if line.strip()], top)


def describe() -> dict:
    """The rule set in a form the screen can show (method panel): phrase rules, subjects, direction words, modifiers."""
    return {
        "version": VERSION,
        "phrases": [{"rule": rid, "topic": topic, "polarity": side, "weight": w, "pattern": p} for rid, topic, side, w, p in PHRASES],
        "subjects": [{"pattern": p, "topic": topic, "up": side} for p, topic, side in SUBJECTS if topic],
        "ignored": [p for p, topic, _ in SUBJECTS if topic is None],
        "up": UP, "down": DOWN, "negators": sorted(NEGATORS) + ["n't", "no longer", "yet to"],
        "amplifiers": sorted(AMPLIFIERS), "softeners": sorted(w.replace("a-", "a ") for w in SOFTENERS),
        "windows": {"after": AFTER, "before": BEFORE, "negation": NEG_WINDOW}, "multipliers": {"amplify": AMPLIFY, "soften": SOFTEN},
    }
