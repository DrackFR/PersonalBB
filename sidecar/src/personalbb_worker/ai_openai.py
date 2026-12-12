"""OpenAI as the second AI provider (SEN-3, 2026-12-12): a translator, not a client.

Every AI feature of the worker builds its request in Anthropic's Messages format and sends it through ai.call /
ai.stream, which reserve the worst-case cost first (aibudget.py). When the user's active provider is OpenAI
(ASK → Ajustes, or the "Conectar IA" dialog), ai.py asks this module to translate that same request to OpenAI's
Responses API (POST /v1/responses — the endpoint OpenAI documents for function calling with its current reasoning
models; Chat Completions does not offer it for all of them) and to translate the answer back to a Messages-format
message. The tool loop, the exposure policy, the cost ledger and every caller stay exactly as they are.

This module sends nothing: it has no HTTP call. The requests go out from ai.call / ai.stream / ai.count_tokens /
ai.ping, behind the consent gate and the reservation (test_ai_openai keeps it that way).

What does not cross over (dropped from the request, never an error): Anthropic's thinking blocks and signatures,
server-side tools (web_search / web_fetch: web search is an Anthropic-only option here), the refusal `fallbacks`
routing and cache_control marks (their presence only decides whether OpenAI's implicit cache write is left on, so
that the reservation's arithmetic — cache write = 1.25 × input — holds for both providers). OpenAI's own reasoning
items come back as `openai_reasoning` blocks (encrypted, stateless: store=false) and are replayed on the next step
of the same answer, as OpenAI asks for tool loops; ai.py drops them when a thread continues on Anthropic.

Prices: US$ per million tokens (input, output, cached input) from developers.openai.com/api/docs/pricing and the
model pages, Standard processing, checked 2026-12-12. A 30-minute cache write costs 1.25 × input. Above 272,000
input tokens the whole request is billed at 2 × input and cache rates and 1.5 × output (rates()).
"""

import json
import re
import time

from .net import SourceError

SOURCE = "OpenAI"
API = "https://api.openai.com/v1"
KEY_NAME = "OPENAI_API_KEY"

PRICES = {
    "gpt-6.3-astra": (8.0, 40.0, 0.40),
    "gpt-6.2-sol": (2.0, 10.0, 0.10),
    "gpt-6.1-terra": (1.0, 5.0, 0.05),
    "gpt-6-luna": (0.10, 0.50, 0.01),
}
PRICES_CHECKED = "2026-12-12"
MODEL_LABELS = {"gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6.1-terra": "GPT-6.1 Terra",
                "gpt-6-luna": "GPT-6 Luna"}
DEFAULT_MODEL = "gpt-6.2-sol"    # OpenAI's "go-to model for everyday work"; Astra is the flagship (4 × the price)
DEFAULT_FAST = "gpt-6-luna"      # what the features that ask for the cheapest model get
LONG_CONTEXT_TOKENS = 272_000    # above this many input tokens: 2 × input and cache rates, 1.5 × output
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # all four models take these; none of them is sent "none"
MIN_OUTPUT_TOKENS = 16           # the API's floor for max_output_tokens

REASONING_BLOCK = "openai_reasoning"


def priced(model) -> str | None:
    """The PRICES entry a model id is charged at: the id itself, or the model of a dated snapshot of it (an answer
    names the snapshot that served it, e.g. "gpt-6.2-sol-2026-11-03"). None: not a model of this table — another
    variant of a family ("…-pro") is not assumed to cost the same."""
    m = str(model or "")
    if m in PRICES:
        return m
    for k in PRICES:
        if m.startswith(k) and re.fullmatch(r"-\d{4}-\d{2}-\d{2}", m[len(k):]):
            return k
    return None


def rates(model: str, input_tokens: int) -> tuple[float, float, float] | None:
    """(input, output, cached input) US$ per million tokens for a request of this size; None for a model that is
    not OpenAI's (ai.cost_of then uses its own tables)."""
    p = PRICES.get(priced(model) or "")
    if p is None:
        return None
    if input_tokens > LONG_CONTEXT_TOKENS:
        return (p[0] * 2, p[1] * 1.5, p[2] * 2)
    return p


def headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


# ------------------------------------------------------------------ Messages request → Responses request

def _text(content) -> str:
    """Plain text of a Messages `content` (a string or a list of blocks; non-text blocks are named, not sent)."""
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "text":
            out.append(str(b.get("text") or ""))
        elif b.get("type") in ("image", "document"):
            out.append(f"[{b['type']} omitted]")
    return "\n".join(x for x in out if x)


def _system(system) -> str:
    return system if isinstance(system, str) else _text(system)


def _media(block: dict) -> dict | None:
    """An image or document block as a Responses content part."""
    src = block.get("source") if isinstance(block.get("source"), dict) else {}
    kind = src.get("type")
    if block.get("type") == "image":
        if kind == "base64":
            return {"type": "input_image", "image_url": f"data:{src.get('media_type') or 'image/png'};base64,{src.get('data') or ''}"}
        if kind == "url":
            return {"type": "input_image", "image_url": str(src.get("url") or "")}
    elif block.get("type") == "document":
        title = str(block.get("title") or "document")
        if kind == "base64":
            media = src.get("media_type") or "application/pdf"
            name = title if "." in title else f"{title}.pdf"
            return {"type": "input_file", "filename": name, "file_data": f"data:{media};base64,{src.get('data') or ''}"}
        if kind == "url":
            return {"type": "input_file", "file_url": str(src.get("url") or "")}
        if kind == "text":
            return {"type": "input_text", "text": f"<document title={json.dumps(title, ensure_ascii=False)}>\n"
                                                  f"{src.get('data') or ''}\n</document>"}
        if kind == "content":
            return {"type": "input_text", "text": _text(src.get("content"))}
    if kind == "file":
        raise ValueError("um arquivo enviado pela Files API da Anthropic não pode seguir para a OpenAI: anexe o "
                         "documento de novo / a file uploaded to Anthropic's Files API cannot be sent to OpenAI")
    return None


def _user_items(content) -> list[dict]:
    """A user turn: tool results first (each answers a function call of the turn before), then the rest."""
    if isinstance(content, str):
        return [{"role": "user", "content": content}] if content else []
    outputs, parts = [], []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "tool_result":
            text = _text(b.get("content"))
            if b.get("is_error"):
                text = f"ERROR: {text}"
            outputs.append({"type": "function_call_output", "call_id": str(b.get("tool_use_id") or ""), "output": text})
        elif t == "text":
            if b.get("text"):
                parts.append({"type": "input_text", "text": str(b["text"])})
        elif t in ("image", "document"):
            part = _media(b)
            if part:
                parts.append(part)
    return outputs + ([{"role": "user", "content": parts}] if parts else [])


def _assistant_items(content) -> list[dict]:
    """An assistant turn in its own order: text, function calls and OpenAI's reasoning items. Anthropic's thinking,
    server-tool and fallback blocks have no meaning here and are left out."""
    if isinstance(content, str):
        return [{"role": "assistant", "content": content}] if content else []
    items: list[dict] = []
    text: list[str] = []

    def flush():
        if text:
            items.append({"role": "assistant", "content": "".join(text)})
            text.clear()

    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            if b.get("text"):
                text.append(str(b["text"]))
        elif t == "tool_use":
            flush()
            items.append({"type": "function_call", "call_id": str(b.get("id") or ""), "name": str(b.get("name") or ""),
                          "arguments": json.dumps(b.get("input") if isinstance(b.get("input"), dict) else {},
                                                  ensure_ascii=False)})
        elif t == REASONING_BLOCK and b.get("encrypted_content"):
            flush()
            items.append({"type": "reasoning", "id": str(b.get("id") or ""), "summary": [],
                          "encrypted_content": b["encrypted_content"]})
    flush()
    return items


def _answered(items: list[dict]) -> list[dict]:
    """Drop function calls without an output and outputs without a call (a thread cut by compaction, or one whose
    server-side tool blocks were left out): the API refuses an unpaired item."""
    calls = {i["call_id"] for i in items if i.get("type") == "function_call"}
    outs = {i["call_id"] for i in items if i.get("type") == "function_call_output"}
    both = calls & outs
    return [i for i in items if i.get("type") not in ("function_call", "function_call_output") or i["call_id"] in both]


def _input(messages) -> list[dict]:
    items: list[dict] = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "user":
            items += _user_items(m.get("content"))
        elif role == "assistant":
            items += _assistant_items(m.get("content"))
        elif role == "system":  # a mid-conversation operator instruction
            t = _text(m.get("content"))
            if t:
                items.append({"role": "developer", "content": t})
    return _answered(items)


def _tools(tools) -> list[dict]:
    """Client tools only ({name, description, input_schema}); a tool with a server `type` runs on Anthropic's side."""
    out = []
    for t in tools or []:
        if not isinstance(t, dict) or not t.get("name") or not isinstance(t.get("input_schema"), dict):
            continue
        if t.get("type") not in (None, "custom"):
            continue
        out.append({"type": "function", "name": t["name"], "description": str(t.get("description") or ""),
                    "parameters": t["input_schema"], "strict": False})  # the schemas are not written for strict mode
    return out


def _tool_choice(tc):
    if not isinstance(tc, dict):
        return None
    kind = tc.get("type")
    if kind == "none":
        return "none"
    if kind == "any":
        return "required"
    if kind == "tool" and tc.get("name"):
        return {"type": "function", "name": tc["name"]}
    return "auto"


def _has_cache_marks(x) -> bool:
    if isinstance(x, dict):
        return isinstance(x.get("cache_control"), dict) or any(_has_cache_marks(v) for v in x.values())
    if isinstance(x, list):
        return any(_has_cache_marks(v) for v in x)
    return False


def request(body: dict, stream: bool = False) -> dict:
    """The Responses request of a Messages-format body (already holding an OpenAI model id: ai._route)."""
    out: dict = {"model": body.get("model"), "input": _input(body.get("messages")), "store": False,
                 "include": ["reasoning.encrypted_content"]}
    system = _system(body.get("system"))
    if system:
        out["instructions"] = system
    if body.get("max_tokens"):
        out["max_output_tokens"] = max(MIN_OUTPUT_TOKENS, int(body["max_tokens"]))
    effort = (body.get("output_config") or {}).get("effort")
    if effort in EFFORTS:
        out["reasoning"] = {"effort": effort}
    fmt = (body.get("output_config") or {}).get("format")
    if isinstance(fmt, dict) and fmt.get("type") == "json_schema" and isinstance(fmt.get("schema"), dict):
        out["text"] = {"format": {"type": "json_schema", "name": "answer", "schema": fmt["schema"], "strict": False}}
    tools = _tools(body.get("tools"))
    if tools:
        out["tools"] = tools
        choice = _tool_choice(body.get("tool_choice"))
        if choice:
            out["tool_choice"] = choice
    if not _has_cache_marks(body):
        # No cache write was reserved for this request (aibudget prices one only with cache_control): switch the
        # implicit breakpoint off, so nothing is billed at the write rate.
        out["prompt_cache_options"] = {"mode": "explicit"}
    if stream:
        out["stream"] = True
    return out


def count_request(body: dict) -> dict:
    """The body of POST /v1/responses/input_tokens for the same request (unbilled; the content still goes out)."""
    full = request(body)
    return {k: full[k] for k in ("model", "input", "instructions", "tools") if k in full}


# ------------------------------------------------------------------ Responses answer → Messages message

def usage(u) -> dict:
    """OpenAI's usage in the ledger's (Anthropic's) classes: `input_tokens` there includes cache reads and writes."""
    u = u if isinstance(u, dict) else {}
    d = u.get("input_tokens_details") if isinstance(u.get("input_tokens_details"), dict) else {}
    cached, written = int(d.get("cached_tokens") or 0), int(d.get("cache_write_tokens") or 0)
    return {"input_tokens": max(0, int(u.get("input_tokens") or 0) - cached - written),
            "cache_read_input_tokens": cached, "cache_creation_input_tokens": written,
            "output_tokens": int(u.get("output_tokens") or 0)}


def _blocks(output) -> tuple[list[dict], bool, bool]:
    """(content blocks, any function call, any refusal) of a response's output items."""
    blocks, calls, refused = [], False, False
    for item in output or []:
        if not isinstance(item, dict):
            continue
        t = item.get("type")
        if t == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and part.get("text"):
                    blocks.append({"type": "text", "text": str(part["text"])})
                elif part.get("type") == "refusal":
                    refused = True
                    if part.get("refusal"):
                        blocks.append({"type": "text", "text": str(part["refusal"])})
        elif t == "function_call":
            if item.get("status") not in (None, "completed"):
                continue  # cut by the output cap: its arguments are not whole
            b = {"type": "tool_use", "id": str(item.get("call_id") or item.get("id") or ""),
                 "name": str(item.get("name") or "")}
            raw = item.get("arguments") or ""
            try:
                parsed = json.loads(raw) if str(raw).strip() else {}
                b["input"] = parsed if isinstance(parsed, dict) else {}
                if not isinstance(parsed, dict):
                    b["_invalid"] = True
            except ValueError:
                b["input"], b["_invalid"] = {}, True
            blocks.append(b)
            calls = True
        elif t == "reasoning" and item.get("encrypted_content"):
            blocks.append({"type": REASONING_BLOCK, "id": str(item.get("id") or ""),
                           "encrypted_content": item["encrypted_content"]})
    return blocks, calls, refused


def message(resp) -> dict:
    """A (non-streamed or final) Response object as a Messages message. A failed response raises SourceError."""
    if not isinstance(resp, dict):
        raise SourceError(SOURCE, "resposta inesperada da API / unexpected API response")
    status = resp.get("status")
    if status == "failed" or (resp.get("error") and status != "completed"):
        err = resp.get("error") if isinstance(resp.get("error"), dict) else {}
        raise SourceError(SOURCE, str(err.get("message") or err.get("code") or "a geração falhou / the generation failed"))
    blocks, calls, refused = _blocks(resp.get("output"))
    reason = (resp.get("incomplete_details") or {}).get("reason") if isinstance(resp.get("incomplete_details"), dict) else None
    if status == "incomplete" and reason == "max_output_tokens":
        stop = "max_tokens"
    elif refused or (status == "incomplete" and reason == "content_filter"):
        stop = "refusal"
    elif calls:
        stop = "tool_use"
    else:
        stop = "end_turn"
    if not calls:  # a turn that does not continue needs no reasoning replay
        blocks = [b for b in blocks if b.get("type") != REASONING_BLOCK]
    out = {"id": resp.get("id"), "model": resp.get("model"), "content": blocks, "stop_reason": stop,
           "stop_details": {"type": "openai", "reason": reason} if reason else None}
    if isinstance(resp.get("usage"), dict):
        out["usage"] = usage(resp["usage"])
    return out


class Acc:
    """The streamed counterpart of message(): fed each server-sent event, it returns what ai.stream yields
    (("text", delta) and ("start", tool_use block)) and ends with the same Messages message. Same surface as
    ai._Acc (model, usage, stop_reason, progress(), message()), so ai.stream books an interrupted answer alike."""

    def __init__(self):
        self.model, self.usage, self.stop_reason, self.stop_details = None, {}, None, None
        self.started, self.bytes, self.searches, self.fallback, self.out_reported = False, 0, 0, False, None
        self.started_at: float | None = None
        self._final: dict | None = None
        self._text: dict[tuple, str] = {}    # (output_index, content_index) → text streamed so far
        self._calls: dict[int, dict] = {}    # output_index → tool_use block being filled
        self._order: list[tuple] = []        # what arrived, in order: ("text", key) | ("call", index)

    def progress(self) -> dict:
        return {"started": self.started, "usage": self.usage, "output_tokens": self.out_reported, "bytes": self.bytes,
                "searches": self.searches, "fallback": self.fallback,
                "seconds": (time.monotonic() - self.started_at) if self.started_at is not None else 0.0}

    def event(self, ev: dict):
        t = ev.get("type")
        if t in ("response.created", "response.in_progress"):
            if not self.started:
                self.started, self.started_at = True, time.monotonic()
            self.model = (ev.get("response") or {}).get("model") or self.model
        elif t == "response.output_item.added":
            item = ev.get("item") or {}
            if item.get("type") == "function_call":
                i = ev.get("output_index")
                b = {"type": "tool_use", "id": str(item.get("call_id") or item.get("id") or ""),
                     "name": str(item.get("name") or ""), "input": {}}
                self._calls[i] = b
                self._order.append(("call", i))
                self.bytes += len(json.dumps(b, ensure_ascii=False).encode("utf-8"))
                return ("start", dict(b))
        elif t == "response.output_text.delta":
            key, d = (ev.get("output_index"), ev.get("content_index")), str(ev.get("delta") or "")
            if key not in self._text:
                self._text[key] = ""
                self._order.append(("text", key))
            self._text[key] += d
            self.bytes += len(d.encode("utf-8"))
            if d:
                return ("text", d)
        elif t in ("response.function_call_arguments.delta", "response.refusal.delta"):
            self.bytes += len(str(ev.get("delta") or "").encode("utf-8"))
        elif t in ("response.completed", "response.incomplete"):
            self._final = message(ev.get("response") or {})
            self.model = self._final.get("model") or self.model
            self.usage = self._final.get("usage") or {}
            self.out_reported = self.usage.get("output_tokens")
            self.stop_reason, self.stop_details = self._final["stop_reason"], self._final["stop_details"]
        elif t == "response.failed":
            message({**(ev.get("response") or {}), "status": "failed"})  # raises with the API's message
        elif t == "error":
            err = ev.get("error") if isinstance(ev.get("error"), dict) else ev
            raise SourceError(SOURCE, str(err.get("message") or err.get("code") or "erro no stream / stream error"))
        return None

    def message(self) -> dict:
        if self._final is not None:
            return self._final
        blocks = []  # the stream stopped before its last event: what arrived, without usage
        for kind, key in self._order:
            if kind == "text" and self._text.get(key):
                blocks.append({"type": "text", "text": self._text[key]})
        return {"model": self.model, "content": blocks, "stop_reason": self.stop_reason,
                "stop_details": self.stop_details, "usage": self.usage}


# ------------------------------------------------------------------ texts

def friendly(e: SourceError) -> SourceError:
    detail = getattr(e, "detail", None)
    code = e.status
    if code == 401:
        msg = "chave inválida ou revogada (OPENAI_API_KEY)"
    elif code == 429:
        ra = getattr(e, "retry_after", None)
        msg = "limite de requisições ou de crédito da API" + (f" — tente em {ra:.0f} s" if ra else "") \
            + (f": {detail}" if detail else "")
    elif code in (500, 502, 503):
        msg = "API da OpenAI sobrecarregada ou indisponível — tente de novo"
    else:
        msg = f"HTTP {code}" + (f": {detail}" if detail else "")
    return SourceError(SOURCE, msg, code)


def ping_text(listing) -> str:
    """The SOURCES test line from GET /v1/models."""
    ids = [m.get("id") for m in (listing.get("data") if isinstance(listing, dict) else None) or [] if isinstance(m, dict)]
    have = [m for m in PRICES if m in ids]
    return f"chave OK · {len(ids)} modelos · disponíveis aqui: {', '.join(MODEL_LABELS[m] for m in have) or '—'}"
