"""Country names, codes and regions shared by the LINE flow pages and the DSET datasets (pure data).

iso2 | iso3 | M49 | English | Portuguese | region. `find` accepts any of them, plus the spellings EIA, USDA, Eurostat, the
Comex Stat and Comtrade use (ALIAS)."""

import unicodedata

REGIONS = {"NAM": ["América do Norte", "North America"], "LAT": ["América Latina e Caribe", "Latin America & Caribbean"], "EUR": ["Europa", "Europe"],
           "CIS": ["Rússia e CEI", "Russia & CIS"], "MEA": ["Oriente Médio", "Middle East"], "AFR": ["África", "Africa"],
           "ASI": ["Ásia", "Asia"], "OCE": ["Oceania", "Oceania"], "OTH": ["Outros", "Other"]}

_T = """US|USA|842|United States|Estados Unidos|NAM
CA|CAN|124|Canada|Canadá|NAM
MX|MEX|484|Mexico|México|NAM
AG|ATG|28|Antigua and Barbuda|Antígua e Barbuda|LAT
AR|ARG|32|Argentina|Argentina|LAT
AW|ABW|533|Aruba|Aruba|LAT
BS|BHS|44|Bahamas|Bahamas|LAT
BB|BRB|52|Barbados|Barbados|LAT
BZ|BLZ|84|Belize|Belize|LAT
BO|BOL|68|Bolivia|Bolívia|LAT
BR|BRA|76|Brazil|Brasil|LAT
CL|CHL|152|Chile|Chile|LAT
CO|COL|170|Colombia|Colômbia|LAT
CR|CRI|188|Costa Rica|Costa Rica|LAT
CU|CUB|192|Cuba|Cuba|LAT
CW|CUW|531|Curacao|Curaçao|LAT
DO|DOM|214|Dominican Republic|República Dominicana|LAT
EC|ECU|218|Ecuador|Equador|LAT
SV|SLV|222|El Salvador|El Salvador|LAT
GT|GTM|320|Guatemala|Guatemala|LAT
GY|GUY|328|Guyana|Guiana|LAT
HT|HTI|332|Haiti|Haiti|LAT
HN|HND|340|Honduras|Honduras|LAT
JM|JAM|388|Jamaica|Jamaica|LAT
NI|NIC|558|Nicaragua|Nicarágua|LAT
PA|PAN|591|Panama|Panamá|LAT
PY|PRY|600|Paraguay|Paraguai|LAT
PE|PER|604|Peru|Peru|LAT
SR|SUR|740|Suriname|Suriname|LAT
TT|TTO|780|Trinidad and Tobago|Trinidad e Tobago|LAT
UY|URY|858|Uruguay|Uruguai|LAT
VE|VEN|862|Venezuela|Venezuela|LAT
AL|ALB|8|Albania|Albânia|EUR
AT|AUT|40|Austria|Áustria|EUR
BA|BIH|70|Bosnia and Herzegovina|Bósnia e Herzegovina|EUR
BE|BEL|56|Belgium|Bélgica|EUR
BG|BGR|100|Bulgaria|Bulgária|EUR
CH|CHE|757|Switzerland|Suíça|EUR
CY|CYP|196|Cyprus|Chipre|EUR
CZ|CZE|203|Czechia|Tchéquia|EUR
DE|DEU|276|Germany|Alemanha|EUR
DK|DNK|208|Denmark|Dinamarca|EUR
EE|EST|233|Estonia|Estônia|EUR
ES|ESP|724|Spain|Espanha|EUR
FI|FIN|246|Finland|Finlândia|EUR
FR|FRA|251|France|França|EUR
GB|GBR|826|United Kingdom|Reino Unido|EUR
GI|GIB|292|Gibraltar|Gibraltar|EUR
GR|GRC|300|Greece|Grécia|EUR
HR|HRV|191|Croatia|Croácia|EUR
HU|HUN|348|Hungary|Hungria|EUR
IE|IRL|372|Ireland|Irlanda|EUR
IS|ISL|352|Iceland|Islândia|EUR
IT|ITA|380|Italy|Itália|EUR
LT|LTU|440|Lithuania|Lituânia|EUR
LU|LUX|442|Luxembourg|Luxemburgo|EUR
LV|LVA|428|Latvia|Letônia|EUR
ME|MNE|499|Montenegro|Montenegro|EUR
MK|MKD|807|North Macedonia|Macedônia do Norte|EUR
MT|MLT|470|Malta|Malta|EUR
NL|NLD|528|Netherlands|Países Baixos|EUR
NO|NOR|579|Norway|Noruega|EUR
PL|POL|616|Poland|Polônia|EUR
PT|PRT|620|Portugal|Portugal|EUR
RO|ROU|642|Romania|Romênia|EUR
RS|SRB|688|Serbia|Sérvia|EUR
SE|SWE|752|Sweden|Suécia|EUR
SI|SVN|705|Slovenia|Eslovênia|EUR
SK|SVK|703|Slovakia|Eslováquia|EUR
TR|TUR|792|Turkiye|Turquia|EUR
XK|XKX|412|Kosovo|Kosovo|EUR
AM|ARM|51|Armenia|Armênia|CIS
AZ|AZE|31|Azerbaijan|Azerbaijão|CIS
BY|BLR|112|Belarus|Belarus|CIS
GE|GEO|268|Georgia|Geórgia|CIS
KZ|KAZ|398|Kazakhstan|Cazaquistão|CIS
KG|KGZ|417|Kyrgyzstan|Quirguistão|CIS
MD|MDA|498|Moldova|Moldávia|CIS
RU|RUS|643|Russia|Rússia|CIS
TJ|TJK|762|Tajikistan|Tajiquistão|CIS
TM|TKM|795|Turkmenistan|Turcomenistão|CIS
UA|UKR|804|Ukraine|Ucrânia|CIS
UZ|UZB|860|Uzbekistan|Uzbequistão|CIS
AE|ARE|784|United Arab Emirates|Emirados Árabes Unidos|MEA
BH|BHR|48|Bahrain|Bahrein|MEA
IL|ISR|376|Israel|Israel|MEA
IQ|IRQ|368|Iraq|Iraque|MEA
IR|IRN|364|Iran|Irã|MEA
JO|JOR|400|Jordan|Jordânia|MEA
KW|KWT|414|Kuwait|Kuwait|MEA
LB|LBN|422|Lebanon|Líbano|MEA
OM|OMN|512|Oman|Omã|MEA
QA|QAT|634|Qatar|Catar|MEA
SA|SAU|682|Saudi Arabia|Arábia Saudita|MEA
SY|SYR|760|Syria|Síria|MEA
YE|YEM|887|Yemen|Iêmen|MEA
AO|AGO|24|Angola|Angola|AFR
BF|BFA|854|Burkina Faso|Burkina Faso|AFR
BJ|BEN|204|Benin|Benim|AFR
BW|BWA|72|Botswana|Botsuana|AFR
CD|COD|180|DR Congo|RD Congo|AFR
CG|COG|178|Congo|Congo|AFR
CI|CIV|384|Cote d'Ivoire|Costa do Marfim|AFR
CM|CMR|120|Cameroon|Camarões|AFR
DJ|DJI|262|Djibouti|Djibuti|AFR
DZ|DZA|12|Algeria|Argélia|AFR
EG|EGY|818|Egypt|Egito|AFR
ET|ETH|231|Ethiopia|Etiópia|AFR
GA|GAB|266|Gabon|Gabão|AFR
GH|GHA|288|Ghana|Gana|AFR
GN|GIN|324|Guinea|Guiné|AFR
GQ|GNQ|226|Equatorial Guinea|Guiné Equatorial|AFR
KE|KEN|404|Kenya|Quênia|AFR
LR|LBR|430|Liberia|Libéria|AFR
LY|LBY|434|Libya|Líbia|AFR
MA|MAR|504|Morocco|Marrocos|AFR
MG|MDG|450|Madagascar|Madagascar|AFR
ML|MLI|466|Mali|Mali|AFR
MR|MRT|478|Mauritania|Mauritânia|AFR
MU|MUS|480|Mauritius|Maurício|AFR
MW|MWI|454|Malawi|Malaui|AFR
MZ|MOZ|508|Mozambique|Moçambique|AFR
NA|NAM|516|Namibia|Namíbia|AFR
NE|NER|562|Niger|Níger|AFR
NG|NGA|566|Nigeria|Nigéria|AFR
RW|RWA|646|Rwanda|Ruanda|AFR
SD|SDN|729|Sudan|Sudão|AFR
SL|SLE|694|Sierra Leone|Serra Leoa|AFR
SN|SEN|686|Senegal|Senegal|AFR
SO|SOM|706|Somalia|Somália|AFR
SS|SSD|728|South Sudan|Sudão do Sul|AFR
TD|TCD|148|Chad|Chade|AFR
TG|TGO|768|Togo|Togo|AFR
TN|TUN|788|Tunisia|Tunísia|AFR
TZ|TZA|834|Tanzania|Tanzânia|AFR
UG|UGA|800|Uganda|Uganda|AFR
ZA|ZAF|710|South Africa|África do Sul|AFR
ZM|ZMB|894|Zambia|Zâmbia|AFR
ZW|ZWE|716|Zimbabwe|Zimbábue|AFR
AF|AFG|4|Afghanistan|Afeganistão|ASI
BD|BGD|50|Bangladesh|Bangladesh|ASI
BN|BRN|96|Brunei|Brunei|ASI
CN|CHN|156|China|China|ASI
HK|HKG|344|Hong Kong|Hong Kong|ASI
ID|IDN|360|Indonesia|Indonésia|ASI
IN|IND|699|India|Índia|ASI
JP|JPN|392|Japan|Japão|ASI
KH|KHM|116|Cambodia|Camboja|ASI
KP|PRK|408|North Korea|Coreia do Norte|ASI
KR|KOR|410|South Korea|Coreia do Sul|ASI
LA|LAO|418|Laos|Laos|ASI
LK|LKA|144|Sri Lanka|Sri Lanka|ASI
MM|MMR|104|Myanmar|Mianmar|ASI
MN|MNG|496|Mongolia|Mongólia|ASI
MO|MAC|446|Macao|Macau|ASI
MY|MYS|458|Malaysia|Malásia|ASI
NP|NPL|524|Nepal|Nepal|ASI
PH|PHL|608|Philippines|Filipinas|ASI
PK|PAK|586|Pakistan|Paquistão|ASI
SG|SGP|702|Singapore|Singapura|ASI
TH|THA|764|Thailand|Tailândia|ASI
TL|TLS|626|Timor-Leste|Timor-Leste|ASI
TW|TWN|490|Taiwan|Taiwan|ASI
VN|VNM|704|Vietnam|Vietnã|ASI
AU|AUS|36|Australia|Austrália|OCE
FJ|FJI|242|Fiji|Fiji|OCE
NC|NCL|540|New Caledonia|Nova Caledônia|OCE
NZ|NZL|554|New Zealand|Nova Zelândia|OCE
PG|PNG|598|Papua New Guinea|Papua-Nova Guiné|OCE"""

COUNTRIES: dict[str, dict] = {}
for _line in _T.splitlines():
    _a, _b, _c, _en, _pt, _r = _line.split("|")
    COUNTRIES[_a] = {"iso2": _a, "iso3": _b, "m49": int(_c), "en": _en, "pt": _pt, "region": _r}


def norm(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in s.lower()).split())


ALIAS = {"uk": "GB", "el": "GR", "turkey": "TR", "burma": "MM", "burma myanmar": "MM", "korea south": "KR", "republic of korea": "KR", "rep of korea": "KR",
         "coreia do sul republica da coreia": "KR", "korea republic of": "KR", "korea": "KR", "korea north": "KP", "russian federation": "RU",
         "viet nam": "VN", "bahama islands": "BS", "the bahamas": "BS", "congo brazzaville": "CG", "congo kinshasa": "CD",
         "democratic republic of the congo": "CD", "dem rep of the congo": "CD", "netherlands antilles": "CW", "cote d ivoire": "CI",
         "ivory coast": "CI", "czech republic": "CZ", "republica tcheca": "CZ", "holanda": "NL", "paises baixos holanda": "NL", "united states of america": "US",
         "usa": "US", "iran islamic republic of": "IR", "syrian arab republic": "SY", "lao pdr": "LA", "united rep of tanzania": "TZ",
         "bolivia plurinational state of": "BO", "bosnia herzegovina": "BA", "north macedonia": "MK", "macedonia": "MK", "macau": "MO",
         "china hong kong sar": "HK", "china macao sar": "MO", "other asia nes": "TW", "brunei darussalam": "BN", "rep of moldova": "MD",
         "taiwan formosa": "TW", "vietna": "VN", "timor leste": "TL", "east timor": "TL", "eswatini": "ZA", "coreia do norte": "KP",
         "peoples republic of china": "CN", "china people s republic of": "CN", "china peoples republic of": "CN", "united arab emirates uae": "AE"}
del ALIAS["eswatini"]
_BY: dict[str, str] = {}
for _k, _v in COUNTRIES.items():
    for _n in (_k, _v["iso3"], _v["en"], _v["pt"]):
        _BY.setdefault(norm(_n), _k)
for _n, _k in ALIAS.items():
    _BY[_n] = _k
BY_M49 = {v["m49"]: k for k, v in COUNTRIES.items()}
BY_M49.update({356: "IN", 250: "FR", 840: "US", 578: "NO", 756: "CH", 158: "TW"})
BY_ISO3 = {v["iso3"]: k for k, v in COUNTRIES.items()}


def find(text) -> str | None:
    """iso2 of a name or code, else None."""
    return _BY.get(norm(str(text)))


def member(iso2: str | None, name: str | None = None) -> dict:
    """{pt, en, parent} of a country for a dataset dimension; an unknown one keeps the publisher's own name."""
    c = COUNTRIES.get(iso2 or "")
    if c:
        return {"pt": c["pt"], "en": c["en"], "parent": c["region"]}
    if name and name.lower().startswith("european union"):
        return {"pt": "União Europeia", "en": "European Union", "parent": "EUR"}
    return {"pt": name or str(iso2), "en": name or str(iso2), "parent": "OTH"}


def label(iso2: str | None, name: str | None = None) -> list[str]:
    m = member(iso2, name)
    return [m["pt"], m["en"]]
