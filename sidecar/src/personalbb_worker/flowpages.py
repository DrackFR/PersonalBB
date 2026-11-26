"""LINE: definitions of the flow pages drawn as a node diagram (pure data; gasflows.py computes them).

European gas (ENTSOG). Every edge names its legs — "<operator><point><direction>", prefixed by "-" when the leg is
subtracted — one per physical flow, so a point published by several operators, or a virtual point repeating its members,
is never added twice. Checked on 2026-11-22: German entries at Dornum (70.8) + Emden EPT1 (OGE 40.3, GUD 27.3) + GTS 2.8
MCM against Gassco's own exit nominations of the week (Dornum 67.3, Emden 71.4).
"""


def _legs(text: str) -> list[str]:
    return text.split()


# node id -> (pt, en, x, y, countries whose points the hub's table lists). Coordinates: the reference diagram's grid.
REGIONAL_NODES = {
    "NO": ("Noruega", "Norway", 0, 0, ["NO"]),
    "LNGN": ("GNL p/ N Europa", "LNG to N Europe", 1, 0, []),
    "RU": ("Rússia", "Russia", 2.35, 0, ["RU", "BY"]),
    "UA": ("Ucrânia", "Ukraine", 3.15, 0, ["UA"]),
    "PROD": ("Produção RU e PB", "UK & NL Production", 0, 1, []),
    "NWE": ("Noroeste da Europa", "NW Europe", 1, 1, ["UK", "IE", "NL", "BE", "LU", "FR", "DE", "DK", "CH", "SE"]),
    "CEE": ("Europa Central", "CE Europe", 1.75, 1, ["PL", "CZ", "SK", "HU", "LT", "LV", "EE", "FI"]),
    "IB": ("Ibéria", "Iberia", 0.1, 2, ["ES", "PT"]),
    "ITA": ("Itália / Áustria", "Italy / Austria", 1, 2, ["IT", "AT"]),
    "SEE": ("Sudeste da Europa", "SE Europe", 2.35, 2, ["GR", "BG", "RO", "RS", "HR", "SI", "MK", "AL", "BA", "MD"]),
    "AZ": ("Azerbaijão", "Azerbaijan", 3.15, 2, ["AZ"]),
    "LNGI": ("GNL p/ Ibéria", "LNG to Iberia", 0.1, 3, []),
    "NAF": ("Norte da África", "North Africa", 1, 3, ["DZ", "LY", "MA"]),
    "LNGM": ("GNL p/ Mediterrâneo", "LNG to Med", 1.75, 3, []),
}

LNG_NWE = _legs("""uk-tso-0001lng-00008entry uk-tso-0001lng-00049entry nl-tso-0001lng-00027entry nl-tso-0001lng-00068entry
  fr-tso-0003lng-00003entry fr-tso-0003lng-00024entry fr-tso-0003lng-00029entry fr-tso-0003lng-00071entry
  be-tso-0001lng-00017entry de-tso-0005lng-00060entry de-tso-0005lng-00078entry de-tso-0009lng-00083entry
  de-tso-0001lng-00079entry de-tso-0018lng-00079entry de-tso-0017lng-00075entry""")
LNG_CEE = _legs("pl-tso-0002lng-00006entry lt-tso-0001lng-00030entry fi-tso-0003lng-00011entry fi-tso-0003lng-00072entry")
LNG_IB = _legs("""es-tso-0006lng-00012entry es-tso-0006lng-00013entry es-tso-0006lng-00016entry es-tso-0006lng-00018entry
  es-tso-0006lng-00021entry es-tso-0006lng-00022entry es-tso-0006lng-00023entry pt-tso-0001lng-00026entry""")
LNG_IT = _legs("""it-tso-0001lng-00004entry it-tso-0001lng-00015entry it-tso-0001lng-00019entry it-tso-0001lng-00069entry
  it-tso-0001lng-00082entry""")
LNG_SEE = _legs("hr-tso-0001lng-00032entry gr-tso-0001lng-00014entry gr-tso-0001lng-00042entry")

NORWAY = _legs("""uk-tso-0001itp-00022entry uk-tso-0001itp-00091entry be-tso-0001itp-00106entry fr-tso-0003itp-00045entry
  nl-tso-0001itp-00160entry de-tso-0009itp-00080entry de-tso-0005itp-00081entry de-tso-0009itp-00126entry
  dk-tso-0001itp-00630entry""")

_KALININGRAD = ["O trânsito para Kaliningrado (Kotlovka − Sakiai) entra líquido; Velké Kapušany conta como trânsito russo até o fim do contrato, 31/12/2024.",
                "Kaliningrad transit (Kotlovka − Sakiai) is netted; Velké Kapušany counts as Russian transit until that contract ended on 31 Dec 2024."]
_NORWAY = ["A ENTSOG classifica tudo o que entra em St Fergus e Easington como norueguês; parte é gás da plataforma britânica.",
           "ENTSOG classifies everything landed at St Fergus and Easington as Norwegian; part of it is UK continental shelf gas."]
_FOS = ["Inclui todos os terminais franceses (também Fos, no Mediterrâneo), porque entram na mesma zona francesa.",
        "Includes every French terminal (Fos, on the Mediterranean, too): they feed the same French zone."]

_AT_FROM_DE = """at-tso-0001itp-00140entry -at-tso-0001itp-00140exit at-tso-0001itp-00007entry -at-tso-0001itp-00007exit
  at-tso-0001itp-00019entry -at-tso-0001itp-00019exit de-tso-0010itp-00291exit de-tso-0010itp-00227exit"""
_CZ_FROM_DE = "cz-tso-0001itp-00537entry -cz-tso-0001itp-00537exit cz-tso-0001itp-00538entry -cz-tso-0001itp-00538exit"
_PL_FROM_DE = "pl-tso-0002itp-00497entry -pl-tso-0002itp-00497exit pl-tso-0001itp-00096entry -pl-tso-0001itp-00096exit"
_PL_FROM_DK = "pl-tso-0002itp-10009entry -pl-tso-0002itp-10009exit"
_IT_FROM_CH = "it-tso-0001itp-00136entry -it-tso-0001itp-00136exit"

# (id, from, to, legs, note | None). A negative net value is drawn from the second node to the first.
REGIONAL_EDGES = [
    ("EGTNONWE", "NO", "NWE", NORWAY, _NORWAY),
    ("EGTLNNWE", "LNGN", "NWE", LNG_NWE, _FOS),
    ("EGTLNCEE", "LNGN", "CEE", LNG_CEE, None),
    ("EGTRUNWE", "RU", "NWE", _legs("""de-tso-0015itp-00250entry de-tso-0016itp-00251entry de-tso-0017itp-00247entry
        de-tso-0018itp-00297entry de-tso-0005itp-00491entry"""),
     ["Entradas do Nord Stream em Greifswald (paradas desde set/2022).", "Nord Stream entries at Greifswald (stopped since Sep 2022)."]),
    ("EGTRUCEE", "RU", "CEE", _legs("""sk-tso-0001itp-00117entry -sk-tso-0001itp-00117exit ee-tso-0001itp-00187entry
        ee-tso-0001itp-00243entry fi-tso-0003itp-00024entry lt-tso-0001itp-00085entry -lt-tso-0001itp-00050exit"""), _KALININGRAD),
    ("EGTRUSEE", "RU", "SEE", _legs("bg-tso-0001itp-00549entry"), ["TurkStream em Strandzha 2.", "TurkStream at Strandzha 2."]),
    ("EGTUACEE", "UA", "CEE", _legs("""sk-tso-0001itp-00421entry -sk-tso-0001itp-00421exit hu-tso-0001itp-10006entry
        -hu-tso-0001itp-10006exit pl-tso-0002itp-10008entry -pl-tso-0002itp-10008exit"""), None),
    ("EGTPUKNL", "PROD", "NWE", _legs("""uk-tso-0001lng-00007entry uk-tso-0001prd-00151entry uk-tso-0001prd-00152entry uk-tso-0001prd-00156entry
        nl-tso-0001prd-00196entry nl-tso-0001prd-00268entry"""),
     ["Sem o gás britânico que entra por St Fergus e Easington (a ENTSOG o conta na Noruega).",
      "Without the UK gas landed at St Fergus and Easington (ENTSOG counts it under Norway)."]),
    ("EGTNWCEE", "NWE", "CEE", _legs(f"{_PL_FROM_DE} {_CZ_FROM_DE} {_PL_FROM_DK}"),
     ["DE→PL, DE→CZ e Baltic Pipe DK→PL, líquidos do fluxo inverso.", "DE→PL, DE→CZ and Baltic Pipe DK→PL, net of reverse flow."]),
    ("EGTNWIBE", "NWE", "IB", _legs("es-tso-0006itp-00304entry -es-tso-0006itp-00304exit"), ["VIP Pirineos.", "VIP Pirineos."]),
    ("EGTNWITA", "NWE", "ITA", _legs(f"{_IT_FROM_CH} {_AT_FROM_DE}"),
     ["Passo Gries (CH→IT) e DE→AT (Oberkappel, Überackern, Kiefersfelden, Lindau).", "Passo Gries (CH→IT) and DE→AT (Oberkappel, Überackern, Kiefersfelden, Lindau)."]),
    ("EGTCEITA", "CEE", "ITA", _legs("""sk-tso-0001itp-00168exit -sk-tso-0001itp-00168entry hu-tso-0001itp-00043exit
        -hu-tso-0001itp-00043entry"""), ["Baumgarten (SK→AT) e Mosonmagyaróvár.", "Baumgarten (SK→AT) and Mosonmagyaróvár."]),
    ("EGTSECEE", "SEE", "CEE", _legs("""hu-tso-0001itp-10013entry -hu-tso-0001itp-10013exit -hu-tso-0001itp-00055exit hu-tso-0001itp-00032entry
        -hu-tso-0001itp-00032exit hu-tso-0001itp-00011entry -hu-tso-0001itp-00011exit"""),
     ["Sérvia, Romênia e Croácia → Hungria, líquido.", "Serbia, Romania and Croatia → Hungary, net."]),
    ("EGTSEITA", "SEE", "ITA", _legs("""it-tso-0001itp-00008entry -it-tso-0001itp-00008exit it-tso-0001itp-00049entry -it-tso-0001itp-00049exit
        at-tso-0001itp-00079entry -at-tso-0001itp-00079exit"""),
     ["TAP em Melendugno, Gorizia e Murfeld, líquidos.", "TAP at Melendugno, Gorizia and Murfeld, net."]),
    ("EGTAZSEE", "AZ", "SEE", _legs("al-tso-0001itp-00274entry"), ["TAP em Kipoi (fronteira Turquia/Grécia).", "TAP at Kipoi (Turkish/Greek border)."]),
    ("EGTLNIBE", "LNGI", "IB", LNG_IB, None),
    ("EGTNAIBE", "NAF", "IB", _legs("es-tso-0006itp-00048entry es-tso-0006itp-00082entry -es-tso-0006itp-00082exit"),
     ["Medgaz em Almería; Tarifa líquida (hoje exporta ao Marrocos).", "Medgaz at Almería; Tarifa net (it now exports to Morocco)."]),
    ("EGTNAITA", "NAF", "ITA", _legs("it-tso-0001itp-00093entry it-tso-0001itp-00074entry"),
     ["Mazara del Vallo (Argélia) e Gela (Líbia).", "Mazara del Vallo (Algeria) and Gela (Libya)."]),
    ("EGTLNITA", "LNGM", "ITA", LNG_IT, None),
    ("EGTLNSEE", "LNGM", "SEE", LNG_SEE, None),
]

# European Gas Hubs: the trading zones and the net flow across each border.
HUB_NODES = {
    "NBP": ("NBP · Reino Unido", "NBP · UK", 0, 0.5, ["UK"]),
    "IE": ("Irlanda", "Ireland", 0, 1.5, ["IE"]),
    "ETF": ("ETF · Dinamarca", "ETF · Denmark", 1.8, 0, ["DK"]),
    "TTF": ("TTF · Holanda", "TTF · Netherlands", 0.9, 0.9, ["NL"]),
    "ZTP": ("ZTP · Bélgica", "ZTP · Belgium", 0.9, 1.9, ["BE"]),
    "THE": ("THE · Alemanha", "THE · Germany", 1.8, 1.3, ["DE"]),
    "PEG": ("PEG · França", "PEG · France", 0.9, 2.9, ["FR"]),
    "PVB": ("PVB · Espanha", "PVB · Spain", 0, 3.3, ["ES"]),
    "PT": ("VTP · Portugal", "VTP · Portugal", 0, 2.4, ["PT"]),
    "CH": ("Suíça", "Switzerland", 1.8, 2.4, ["CH"]),
    "PL": ("VTP · Polônia", "VTP · Poland", 2.7, 0.1, ["PL"]),
    "CZ": ("VTP · Tchéquia", "VTP · Czechia", 2.7, 1, ["CZ"]),
    "SK": ("VTP · Eslováquia", "VTP · Slovakia", 3.5, 1, ["SK"]),
    "CEGH": ("CEGH · Áustria", "CEGH · Austria", 2.7, 2, ["AT"]),
    "MGP": ("MGP · Hungria", "MGP · Hungary", 3.5, 2, ["HU"]),
    "PSV": ("PSV · Itália", "PSV · Italy", 2.2, 3.3, ["IT"]),
}
HUB_EDGES = [
    ("HUBTTFTHE", "TTF", "THE", _legs("""nl-tso-0001itp-10012exit -nl-tso-0001itp-10012entry nl-tso-0001itp-10010exit nl-tso-0001itp-00151exit
        nl-tso-0001itp-00071exit"""), ["VIP TTF-THE-H e -L, Vlieghuis e Haanrade.", "VIP TTF-THE-H and -L, Vlieghuis and Haanrade."]),
    ("HUBZTPTHE", "ZTP", "THE", _legs("be-tso-0001itp-00614exit -be-tso-0001itp-00614entry"), None),
    ("HUBTTFZTP", "TTF", "ZTP", _legs("be-tso-0001itp-00555entry -be-tso-0001itp-00555exit be-tso-0001itp-00648entry -be-tso-0001itp-00648exit"), None),
    ("HUBPEGZTP", "PEG", "ZTP", _legs("fr-tso-0003itp-00526exit -fr-tso-0003itp-00526entry"), None),
    ("HUBPEGTHE", "PEG", "THE", _legs("fr-tso-0003itp-00137exit"), None),
    ("HUBPEGCH", "PEG", "CH", _legs("fr-tso-0003itp-00039exit"), None),
    ("HUBPEGPVB", "PEG", "PVB", _legs("es-tso-0006itp-00304entry -es-tso-0006itp-00304exit"), None),
    ("HUBPVBPT", "PVB", "PT", _legs("pt-tso-0001itp-00286entry -pt-tso-0001itp-00286exit"), None),
    ("HUBNBPZTP", "NBP", "ZTP", _legs("be-tso-0001itp-00061entry -be-tso-0001itp-00061exit"), None),
    ("HUBNBPTTF", "NBP", "TTF", _legs("uk-tso-0004itp-00207entry -uk-tso-0004itp-00207exit"), None),
    ("HUBNBPIE", "NBP", "IE", _legs("uk-tso-0001itp-00090exit"), None),
    ("HUBETFPL", "ETF", "PL", _legs(_PL_FROM_DK), None),
    ("HUBETFTHE", "ETF", "THE", _legs("dk-tso-0001itp-10011exit -dk-tso-0001itp-10011entry"), None),
    ("HUBTHEPL", "THE", "PL", _legs(_PL_FROM_DE), None),
    ("HUBTHECZ", "THE", "CZ", _legs(_CZ_FROM_DE), None),
    ("HUBTHEAT", "THE", "CEGH", _legs(_AT_FROM_DE), None),
    ("HUBCHTHE", "CH", "THE", _legs("de-tso-0007itp-00544entry -de-tso-0007itp-00544exit"), None),
    ("HUBCHPSV", "CH", "PSV", _legs(_IT_FROM_CH), None),
    ("HUBSKCZ", "SK", "CZ", _legs("sk-tso-0001itp-00051exit -sk-tso-0001itp-00051entry"), None),
    ("HUBSKAT", "SK", "CEGH", _legs("sk-tso-0001itp-00168exit -sk-tso-0001itp-00168entry"), None),
    ("HUBHUSK", "MGP", "SK", _legs("hu-tso-0001itp-00027exit -hu-tso-0001itp-00027entry"), None),
    ("HUBATHU", "CEGH", "MGP", _legs("hu-tso-0001itp-00043entry -hu-tso-0001itp-00043exit"), None),
    ("HUBATIT", "CEGH", "PSV", _legs("it-tso-0001itp-00040entry -it-tso-0001itp-00040exit"), None),
    ("HUBPLSK", "PL", "SK", _legs("sk-tso-0001itp-00177entry -sk-tso-0001itp-00177exit"), None),
]

# LNG send-out: terminals per country (the arrows are terminal → country).
LNG_COUNTRIES = {"UK": ("Reino Unido", "United Kingdom"), "NL": ("Holanda", "Netherlands"), "BE": ("Bélgica", "Belgium"), "FR": ("França", "France"),
                 "DE": ("Alemanha", "Germany"), "PL": ("Polônia", "Poland"), "LT": ("Lituânia", "Lithuania"), "FI": ("Finlândia", "Finland"),
                 "ES": ("Espanha", "Spain"), "PT": ("Portugal", "Portugal"), "IT": ("Itália", "Italy"), "HR": ("Croácia", "Croatia"),
                 "GR": ("Grécia", "Greece")}
TERMINALS = {
    "uk-tso-0001lng-00008entry": "Isle of Grain", "uk-tso-0001lng-00049entry": "Milford Haven", "nl-tso-0001lng-00027entry": "Gate",
    "nl-tso-0001lng-00068entry": "Eems", "fr-tso-0003lng-00003entry": "Dunkerque", "fr-tso-0003lng-00024entry": "Montoir",
    "fr-tso-0003lng-00029entry": "Fos", "fr-tso-0003lng-00071entry": "Le Havre", "be-tso-0001lng-00017entry": "Zeebrugge",
    "de-tso-0005lng-00060entry": "Brunsbüttel", "de-tso-0005lng-00078entry": "Stade", "de-tso-0009lng-00083entry": "Wilhelmshaven",
    "de-tso-0001lng-00079entry": "Baltic (GASCADE)", "de-tso-0018lng-00079entry": "Baltic (Fluxys)",
    "pl-tso-0002lng-00006entry": "Świnoujście", "lt-tso-0001lng-00030entry": "Klaipėda", "fi-tso-0003lng-00072entry": "Inkoo",
    "es-tso-0006lng-00012entry": "Barcelona", "es-tso-0006lng-00013entry": "Bilbao", "es-tso-0006lng-00016entry": "El Musel",
    "es-tso-0006lng-00018entry": "Huelva", "es-tso-0006lng-00021entry": "Mugardos", "es-tso-0006lng-00022entry": "Cartagena",
    "es-tso-0006lng-00023entry": "Sagunto", "pt-tso-0001lng-00026entry": "Sines", "it-tso-0001lng-00004entry": "OLT Livorno",
    "it-tso-0001lng-00015entry": "Cavarzere", "it-tso-0001lng-00019entry": "Panigaglia", "it-tso-0001lng-00069entry": "Piombino",
    "it-tso-0001lng-00082entry": "Ravenna", "hr-tso-0001lng-00032entry": "Krk", "gr-tso-0001lng-00014entry": "Revithoussa",
    "gr-tso-0001lng-00042entry": "Alexandroupolis",
}

# The Select Page tree (#34): region > group > page id. Only pages with a real source.
TREE = [
    {"id": "AMER", "pt": "Américas", "en": "Americas", "groups": [
        {"pt": "Agricultura", "en": "Agriculture", "pages": ["BRAG"]},
        {"pt": "Gás natural", "en": "Natural Gas", "pages": ["USGAS", "USLNG"]},
        {"pt": "Petróleo", "en": "Oil", "pages": ["PADD", "USCRUDE"]}]},
    {"id": "APAC", "pt": "APAC", "en": "APAC", "groups": [
        {"pt": "Gás natural", "en": "Natural Gas", "pages": ["APACLNG"]}]},
    {"id": "EMEA", "pt": "EMEA", "en": "EMEA", "groups": [
        {"pt": "Gás natural", "en": "Natural Gas", "pages": ["EUHUBS", "EUSTOR", "EUGAS", "EULNG"]},
        {"pt": "Energia elétrica", "en": "Power", "pages": ["EUPOWER", "GBPOWER"]}]},
    {"id": "GLOB", "pt": "Global", "en": "Global", "groups": [
        {"pt": "Agricultura", "en": "Agriculture", "pages": ["SOY", "CORN", "WHEAT"]},
        {"pt": "Energia", "en": "Energy", "pages": ["CRUDE", "LNG", "REFINED", "COAL"]},
        {"pt": "Metais", "en": "Metals", "pages": ["IRON", "COPPER"]},
        {"pt": "Navegação", "en": "Shipping", "pages": ["CHOKE"]}]},
]
PAGES = {
    "EUGAS": ("Fluxos regionais de gás", "Regional Gas Flows"), "EUHUBS": ("Hubs europeus de gás", "European Gas Hubs"),
    "EUSTOR": ("Estoques europeus de gás", "European Gas Storage"), "EULNG": ("Envio de GNL à rede", "European LNG Send-out"),
    "EUPOWER": ("Intercâmbio elétrico europeu", "European Power Flows"), "GBPOWER": ("Interconectores britânicos", "GB Interconnectors"),
    "USGAS": ("Comércio de gás dos EUA", "US Natural Gas Trade"), "USLNG": ("Exportações de GNL dos EUA", "US LNG Exports"),
    "PADD": ("Movimentos entre PADDs", "US PADD Movements"), "USCRUDE": ("Exportações de petróleo dos EUA", "US Crude Exports"),
    "BRAG": ("Exportações agrícolas do Brasil", "Brazil Agriculture Exports"),
    "APACLNG": ("Importações de GNL da Ásia", "APAC LNG Imports"), "SOY": ("Soja", "Soybeans"), "CORN": ("Milho", "Corn"),
    "WHEAT": ("Trigo", "Wheat"), "CRUDE": ("Petróleo bruto", "Crude Oil"), "LNG": ("GNL", "LNG"), "REFINED": ("Derivados de petróleo", "Refined Products"),
    "COAL": ("Carvão", "Coal"), "IRON": ("Minério de ferro", "Iron Ore"), "COPPER": ("Concentrado de cobre", "Copper Concentrate"),
    "CHOKE": ("Estreitos e canais", "Shipping Chokepoints"),
}
