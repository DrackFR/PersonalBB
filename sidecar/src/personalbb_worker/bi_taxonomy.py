"""BI taxonomy: industry / strategy nodes, their data series, peer companies and dictionaries (pure data, no I/O).

SERIES: id -> {id, pt, en, unit, freq, kind, good}. kind says how a change is measured — "pct" (% change of a level),
"pp" (difference in percentage points of a rate or ratio), "diff" (difference in the series' unit, e.g. payrolls).
good: up | down | none. Every id was read through app._series (or the keyless FRED CSV) on 2026-11-25; the labels are
this module's own because several SGS ids come back without one.

NODES: one row per node {id, pt, en, parent, aliases, words (title/lead dictionary, accent-folded phrases; a trailing *
matches any ending), br / us peer tickers, br_ind / us_ind TradingView industry names for dynamic peers, series,
events (regex on economic-calendar titles), links (terminal commands)}. A parent's series are its own plus a sample of
its children's (series_of). THEMES, SPOTLIGHTS and SURVEYS are the dictionaries of those pages.
"""

import re
import unicodedata

REGIONS = [("BR", "Brasil", "Brazil"), ("LATAM", "América Latina", "Latin America"), ("NA", "América do Norte", "North America"),
           ("EMEA", "EMEA", "EMEA"), ("APAC", "Ásia-Pacífico", "Asia-Pacific"), ("GLOBAL", "Global", "Global")]
COVERAGES = [("industry", "Indústria", "Industry"), ("company", "Empresa", "Company"), ("credit", "Crédito", "Credit"), ("macro", "Macro", "Macro"),
             ("ficc", "Juros/Câmbio/Commodities", "Rates/FX/Commodities"), ("strategy", "Estratégia de ações", "Equity strategy"), ("esg", "ESG", "ESG"),
             ("policy", "Política/Jurídico", "Policy/Legal"), ("data", "Dados", "Data")]
VIEWS = [("best", "Best of BI", "Best of BI"), ("featured", "Destaques", "Featured"), ("deep", "Deep Dives", "Deep Dives"),
         ("marque", "Relatórios principais", "Marque Reports"), ("theme", "Temas", "Themes"), ("all", "Tudo (mais recentes)", "All (latest)"),
         ("saved", "Meus relatórios salvos", "My Saved Reports")]
KINDS = [("paper", "Artigo acadêmico", "Research paper"), ("analysis", "Análise", "Analysis"), ("data", "Divulgação de dados", "Data release"),
         ("policy", "Política/regulação", "Policy"), ("speech", "Discurso", "Speech"), ("news", "Notícia setorial", "Trade news")]

# id | pt | en | unit | freq | kind | good
_SERIES = """
BLS:CUUR0000SEED03|CPI telefonia móvel (EUA)|US CPI: wireless telephone services|índice|M|pct|none
FRED:CUSR0000SEEE|CPI tecnologia da informação (EUA)|US CPI: information technology goods and services|índice|M|pct|none
FRED:CES5051700001|Emprego em telecomunicações (EUA)|US telecom employment|mil|M|pct|up
WB:IT.NET.USER.ZS.BRA|Usuários de internet (Brasil)|Internet users, Brazil|% pop.|A|pp|up
WB:IT.CEL.SETS.P2.BRA|Assinaturas móveis por 100 hab. (Brasil)|Mobile subscriptions per 100 people, Brazil|por 100 hab.|A|pct|up
FRED:TOTALSA|Vendas de veículos (EUA, anualizado)|US total vehicle sales (SAAR)|mi un.|M|pct|up
FRED:AISRSA|Estoque/vendas de automóveis (EUA)|US auto inventory/sales ratio|razão|M|pct|none
FRED:HTRUCKSSAAR|Vendas de caminhões pesados (EUA)|US heavy truck sales (SAAR)|mi un.|M|pct|up
FRED:CUSR0000SETA01|CPI veículos novos (EUA)|US CPI: new vehicles|índice|M|pct|none
FRED:CUSR0000SETA02|CPI veículos usados (EUA)|US CPI: used cars and trucks|índice|M|pct|none
SGS:1378|Vendas de autoveículos (Brasil)|Brazil vehicle sales|unid.|M|pct|up
SGS:1373|Produção de autoveículos (Brasil)|Brazil vehicle output|unid.|M|pct|up
SGS:7384|Vendas de automóveis nas concessionárias (Brasil)|Brazil dealer car sales|unid.|M|pct|up
IPEA:ANFAVE12_QCAMINM12|Produção de caminhões (Brasil)|Brazil truck output|unid.|M|pct|up
IPEA:FENABRAVE12_VENDVETOT12|Emplacamentos de autoveículos (Brasil)|Brazil vehicle registrations|unid.|M|pct|up
FRED:RSAFS|Vendas no varejo (EUA)|US retail and food services sales|US$ mi|M|pct|up
FRED:ECOMPCTSA|Comércio eletrônico no varejo (EUA)|US e-commerce share of retail sales|%|Q|pp|up
SGS:1455|Volume de vendas no varejo (Brasil)|Brazil retail sales volume|índice|M|pct|up
SGS:28473|Volume de vendas no varejo, dessaz. (Brasil)|Brazil retail sales volume, s.a.|índice|M|pct|up
FRED:HOUST|Casas iniciadas (EUA)|US housing starts (SAAR)|mil un.|M|pct|up
FRED:PERMIT|Licenças de construção (EUA)|US building permits (SAAR)|mil un.|M|pct|up
FRED:HSN1F|Vendas de casas novas (EUA)|US new home sales (SAAR)|mil un.|M|pct|up
IPEA:FGV12_ICSTCA12|Confiança da construção FGV (Brasil)|Brazil construction confidence (FGV)|índice|M|pct|up
FRED:RSFSDP|Vendas de bares e restaurantes (EUA)|US food services and drinking places sales|US$ mi|M|pct|up
FRED:UMCSENT|Confiança do consumidor Michigan|U. Michigan consumer sentiment|índice|M|diff|up
FRED:PCEDG|Consumo de bens duráveis (EUA)|US PCE: durable goods|US$ bi|M|pct|up
FRED:PSAVERT|Taxa de poupança pessoal (EUA)|US personal saving rate|%|M|pp|none
SGS:4393|Confiança do consumidor (Brasil)|Brazil consumer confidence|índice|M|diff|up
FRED:APU0000703112|Carne moída (EUA, preço médio)|US ground beef average price|US$/lb|M|pct|none
FRED:PBEEFUSDM|Carne bovina (preço global FMI)|Beef, global price (IMF)|US¢/lb|M|pct|none
YF:LE=F|Boi vivo (CME)|Live cattle futures (CME)|US¢/lb|D|pct|none
IPEA:ABATE12_ABPEBV12|Abate de bovinos (Brasil)|Brazil cattle slaughter (carcass weight)|mil t|M|pct|up
IPEA:ABATE12_ABPEFR12|Abate de frangos (Brasil)|Brazil chicken slaughter (carcass weight)|mil t|M|pct|up
IPEA:PIMPFN12_QIIGNNAS112|Produção industrial: alimentos (Brasil)|Brazil industrial output: food|índice|M|pct|up
FRED:MRTSSM4451USS|Vendas de supermercados (EUA)|US grocery store sales|US$ mi|M|pct|up
FRED:RSGCS|Vendas de mercearias, prévia (EUA)|US grocery store sales, advance|US$ mi|M|pct|up
FRED:CPIUFDSL|CPI alimentos (EUA)|US CPI: food|índice|M|pct|down
FRED:WPU02|PPI alimentos processados (EUA)|US PPI: processed foods and feeds|índice|M|pct|none
YF:ZS=F|Soja (CBOT)|Soybeans (CBOT)|US¢/bu|D|pct|none
YF:ZC=F|Milho (CBOT)|Corn (CBOT)|US¢/bu|D|pct|none
YF:KC=F|Café arábica (ICE)|Arabica coffee (ICE)|US¢/lb|D|pct|none
YF:SB=F|Açúcar nº 11 (ICE)|Sugar no. 11 (ICE)|US¢/lb|D|pct|none
FRED:PSOYBUSDM|Soja (preço global FMI)|Soybeans, global price (IMF)|US$/t|M|pct|none
FRED:PMAIZMTUSDM|Milho (preço global FMI)|Corn, global price (IMF)|US$/t|M|pct|none
FRED:PWHEAMTUSDM|Trigo (preço global FMI)|Wheat, global price (IMF)|US$/t|M|pct|none
FRED:PCOFFOTMUSDM|Café outros arábicas (FMI)|Coffee, other mild arabica (IMF)|US¢/lb|M|pct|none
FRED:PSUGAISAUSDM|Açúcar (preço global FMI)|Sugar, global price (IMF)|US¢/lb|M|pct|none
CFTC:005602.NET_MM|Soja: posição líquida managed money|Soybeans: net managed-money position|contratos|W|diff|none
YF:CL=F|Petróleo WTI (futuro)|WTI crude futures|US$/barril|D|pct|none
YF:BZ=F|Petróleo Brent (futuro)|Brent crude futures|US$/barril|D|pct|none
YF:NG=F|Gás natural Henry Hub (futuro)|Henry Hub natural gas futures|US$/MMBtu|D|pct|none
YF:TTF=F|Gás natural TTF (Europa)|TTF natural gas (Europe)|€/MWh|D|pct|none
FRED:DCOILWTICO|WTI à vista|WTI spot|US$/barril|D|pct|none
FRED:DCOILBRENTEU|Brent à vista|Brent spot|US$/barril|D|pct|none
FRED:DHHNGSP|Henry Hub à vista|Henry Hub spot|US$/MMBtu|D|pct|none
FRED:GASREGW|Gasolina no varejo (EUA)|US retail gasoline|US$/galão|W|pct|none
FRED:GASDESW|Diesel no varejo (EUA)|US retail diesel|US$/galão|W|pct|none
FRED:DGASNYH|Gasolina atacado (porto de NY)|Wholesale gasoline, NY Harbor|US$/galão|D|pct|none
FRED:DHOILNYH|Óleo de aquecimento (porto de NY)|Heating oil, NY Harbor|US$/galão|D|pct|none
FRED:DJFUELUSGULF|Querosene de aviação (Golfo)|Jet fuel, US Gulf|US$/galão|D|pct|none
FRED:PNGASJPUSDM|GNL Ásia (preço FMI)|LNG, Asia (IMF price)|US$/MMBtu|M|pct|none
FRED:PNGASEUUSDM|Gás natural Europa (preço FMI)|Natural gas, EU (IMF price)|US$/MMBtu|M|pct|none
FRED:PCOALAUUSDM|Carvão Austrália (preço FMI)|Coal, Australia (IMF price)|US$/t|M|pct|none
FRED:IPN213111S|Perfuração de poços (EUA)|US drilling of oil and gas wells|índice|M|pct|up
FRED:CAPUTLG324S|Utilização: refino e carvão (EUA)|US capacity utilization: petroleum products|%|M|pp|up
EIA:CRUDESTOCKS|Estoques comerciais de petróleo (EUA)|US commercial crude stocks|mil barris|W|pct|none
EIA:CRUDEPROD|Produção de petróleo (EUA)|US crude oil production|mil b/d|W|pct|up
EIA:REFUTIL|Utilização das refinarias (EUA)|US refinery utilization|%|W|pp|up
EIA:NGSTORAGE|Estoques de gás natural (EUA)|US natural gas storage|bcf|W|pct|none
CFTC:067651.NET_MM|WTI: posição líquida managed money|WTI: net managed-money position|contratos|W|diff|none
IPEA:ANP12_PDPET12|Produção de petróleo (Brasil)|Brazil oil output|mil b/d|M|pct|up
IPEA:ANP12_PDGASN12|Produção de gás natural (Brasil)|Brazil natural gas output|mi boe/d|M|pct|up
IPEA:PIMPFN12_QIIGNNAS1012|Produção industrial: derivados e biocombustíveis (Brasil)|Brazil industrial output: refining and biofuels|índice|M|pct|up
YF:XLE|ETF Energy Select (XLE)|Energy Select Sector ETF (XLE)|US$|D|pct|up
CRACK:321|Crack 3-2-1 (derivado)|3-2-1 crack spread (derived)|US$/barril|D|diff|none
YF:ICLN|ETF energia limpa global (ICLN)|Global Clean Energy ETF (ICLN)|US$|D|pct|up
YF:TAN|ETF solar (TAN)|Solar ETF (TAN)|US$|D|pct|up
YF:LIT|ETF lítio e baterias (LIT)|Lithium & Battery Tech ETF (LIT)|US$|D|pct|up
YF:URA|ETF urânio (URA)|Uranium ETF (URA)|US$|D|pct|up
YF:KRBN|ETF carbono (KRBN)|Global Carbon ETF (KRBN)|US$|D|pct|none
IPEA:ONS12_SOL12|Geração solar (SIN)|Brazil solar generation|MWmed|M|pct|up
IPEA:ONS12_EOL12|Geração eólica (SIN)|Brazil wind generation|MWmed|M|pct|up
IPEA:ONS12_HIDR12|Geração hidráulica (SIN)|Brazil hydro generation|MWmed|M|pct|none
WB:EG.ELC.RNEW.ZS.BRA|Eletricidade renovável (Brasil)|Renewable electricity output, Brazil|%|A|pp|up
FRED:DRTSCILM|SLOOS: aperto do crédito a empresas (EUA)|SLOOS: net tightening, C&I loans (large firms)|%|Q|pp|down
FRED:DRTSCLCC|SLOOS: aperto em cartão de crédito (EUA)|SLOOS: net tightening, credit cards|%|Q|pp|down
FRED:DRCCLACBS|Inadimplência em cartões (bancos EUA)|US bank credit-card delinquency|%|Q|pp|down
FRED:DRCLACBS|Inadimplência ao consumidor (bancos EUA)|US bank consumer-loan delinquency|%|Q|pp|down
FRED:DRALACBS|Inadimplência total (bancos EUA)|US bank delinquency, all loans|%|Q|pp|down
FRED:DRSFRMACBS|Inadimplência imobiliária residencial (EUA)|US residential mortgage delinquency|%|Q|pp|down
FRED:DRCRELEXFACBS|Inadimplência imóveis comerciais (EUA)|US commercial real-estate delinquency|%|Q|pp|down
FRED:TOTBKCR|Crédito bancário total (EUA)|US bank credit|US$ bi|W|pct|up
FRED:TOTCI|Empréstimos C&I (EUA)|US commercial and industrial loans|US$ bi|W|pct|up
FRED:CONSUMER|Empréstimos ao consumidor (EUA)|US consumer loans|US$ bi|M|pct|up
FRED:DPSACBW027SBOG|Depósitos bancários (EUA)|US bank deposits|US$ bi|W|pct|up
FRED:NFCI|Condições financeiras (Fed Chicago)|Chicago Fed financial conditions|índice|W|diff|down
FRED:STLFSI4|Estresse financeiro (Fed St. Louis)|St. Louis Fed financial stress|índice|W|diff|down
FRED:MORTGAGE30US|Hipoteca 30 anos (EUA)|US 30-year mortgage rate|%|W|pp|down
SGS:20539|Saldo de crédito do SFN (Brasil)|Brazil credit outstanding|R$ mi|M|pct|up
SGS:20714|Juros médios do crédito (Brasil)|Brazil average lending rate|% a.a.|M|pp|down
SGS:20786|Spread médio, recursos livres (Brasil)|Brazil average spread, free credit|pp|M|pp|down
SGS:21082|Inadimplência do crédito total (Brasil)|Brazil credit delinquency, total|%|M|pp|down
SGS:21084|Inadimplência: pessoas físicas (Brasil)|Brazil delinquency: households|%|M|pp|down
SGS:21086|Inadimplência PJ, recursos livres (Brasil)|Brazil delinquency: companies, free credit|%|M|pp|down
SGS:21112|Inadimplência PF, recursos livres (Brasil)|Brazil delinquency: households, free credit|%|M|pp|down
SGS:21129|Inadimplência do cartão de crédito (Brasil)|Brazil credit-card delinquency|%|M|pp|down
SGS:29037|Endividamento das famílias (Brasil)|Brazil household debt to income|%|M|pp|down
SGS:29265|Comprometimento de renda (Brasil)|Brazil household debt service ratio|%|M|pp|down
BIS:WS_CREDIT_GAP.Q.BR.P.A.C|Hiato crédito/PIB (BIS, Brasil)|Credit-to-GDP gap, Brazil (BIS)|pp|Q|pp|none
WB:CM.MKT.LCAP.GD.ZS.BRA|Capitalização da bolsa/PIB (Brasil)|Market capitalization, Brazil|% PIB|A|pp|up
FRED:CPIMEDSL|CPI saúde (EUA)|US CPI: medical care|índice|M|pct|none
FRED:PCU325412325412|PPI preparações farmacêuticas (EUA)|US PPI: pharmaceutical preparations|índice|M|pct|none
FRED:CES6562000001|Emprego em saúde (EUA)|US health care employment|mil|M|pct|up
FRED:PCU62216221|PPI hospitais gerais (EUA)|US PPI: general hospitals|índice|M|pct|none
FRED:IPG3254S|Produção: farmacêutica (EUA)|US industrial output: pharmaceuticals|índice|M|pct|up
FRED:CUSR0000SEMD|CPI serviços hospitalares (EUA)|US CPI: hospital services|índice|M|pct|none
IPEA:PIMPFN12_QIIGNNAS1212|Produção industrial: farmacêutica (Brasil)|Brazil industrial output: pharmaceuticals|índice|M|pct|up
WB:SH.XPD.CHEX.GD.ZS.BRA|Gasto em saúde/PIB (Brasil)|Health expenditure, Brazil|% PIB|A|pp|none
FRED:IPMAN|Produção da manufatura (EUA)|US manufacturing output|índice|M|pct|up
FRED:INDPRO|Produção industrial (EUA)|US industrial production|índice|M|pct|up
FRED:DGORDER|Pedidos de bens duráveis (EUA)|US durable goods orders|US$ mi|M|pct|up
FRED:NEWORDER|Pedidos de bens de capital ex-defesa e aviões (EUA)|US core capital goods orders|US$ mi|M|pct|up
FRED:TCU|Utilização da capacidade (EUA)|US capacity utilization|%|M|pp|up
FRED:TSIFRGHT|Índice de transporte de cargas (EUA)|US freight transportation index|índice|M|pct|up
FRED:RAILFRTCARLOADSD11|Carga ferroviária: vagões (EUA)|US rail freight carloads|vagões|M|pct|up
FRED:RAILFRTINTERMODALD11|Ferrovia intermodal (EUA)|US rail intermodal traffic|unid.|M|pct|up
FRED:FRGSHPUSM649NCIS|Cass: embarques (EUA)|Cass freight index: shipments|índice|M|pct|up
FRED:TRUCKD11|Tonelagem rodoviária (EUA)|US truck tonnage|índice|M|pct|up
FRED:AIRRPMTSID11|Passageiros-milha aéreos (EUA)|US air revenue passenger miles|mil milhas|M|pct|up
FRED:ADEFNO|Pedidos de defesa (EUA)|US defense capital goods orders|US$ mi|M|pct|up
FRED:ANDENO|Pedidos de bens de capital civis (EUA)|US nondefense capital goods orders|US$ mi|M|pct|up
YF:BDRY|ETF frete marítimo a granel (BDRY)|Dry bulk freight ETF (BDRY)|US$|D|pct|none
IPEA:CNI12_NUCAP12|Utilização da capacidade CNI (Brasil)|Brazil capacity utilization (CNI)|%|M|pp|up
IPEA:CE12_CUTIND12|Utilização da capacidade FGV (Brasil)|Brazil capacity utilization (FGV)|%|M|pp|up
SGS:28503|Produção industrial, dessaz. (Brasil)|Brazil industrial output, s.a.|índice|M|pct|up
IPEA:PIMPFN12_QIIGNNAS1612|Produção industrial: produtos de metal (Brasil)|Brazil industrial output: metal products|índice|M|pct|up
FRED:TTLCONS|Gastos em construção (EUA)|US construction spending|US$ mi|M|pct|up
YF:TIO=F|Minério de ferro 62% (futuro)|Iron ore 62% futures|US$/t|D|pct|none
YF:HG=F|Cobre (COMEX)|Copper (COMEX)|US$/lb|D|pct|none
YF:ALI=F|Alumínio (COMEX)|Aluminum (COMEX)|US$/t|D|pct|none
YF:GC=F|Ouro (COMEX)|Gold (COMEX)|US$/oz|D|pct|none
FRED:PIORECRUSDM|Minério de ferro (preço FMI)|Iron ore (IMF price)|US$/t|M|pct|none
FRED:PCOPPUSDM|Cobre (preço FMI)|Copper (IMF price)|US$/t|M|pct|none
FRED:PALUMUSDM|Alumínio (preço FMI)|Aluminum (IMF price)|US$/t|M|pct|none
FRED:PNICKUSDM|Níquel (preço FMI)|Nickel (IMF price)|US$/t|M|pct|none
FRED:PZINCUSDM|Zinco (preço FMI)|Zinc (IMF price)|US$/t|M|pct|none
FRED:WPU101|PPI ferro e aço (EUA)|US PPI: iron and steel|índice|M|pct|none
FRED:WPU1017|PPI laminados de aço (EUA)|US PPI: steel mill products|índice|M|pct|none
FRED:WPU0911|PPI celulose (EUA)|US PPI: wood pulp|índice|M|pct|none
FRED:PCU325211325211|PPI resinas plásticas (EUA)|US PPI: plastics and resins|índice|M|pct|none
FRED:PCU325311325311|PPI fertilizantes nitrogenados (EUA)|US PPI: nitrogenous fertilizers|índice|M|pct|none
FRED:IPG331S|Produção: metais primários (EUA)|US industrial output: primary metals|índice|M|pct|up
FRED:IPG325S|Produção: químicos (EUA)|US industrial output: chemicals|índice|M|pct|up
FRED:IPG322S|Produção: papel (EUA)|US industrial output: paper|índice|M|pct|up
IPEA:IBSIE12_QSCAB12|Produção de aço bruto (Brasil)|Brazil crude steel output|mil t|M|pct|up
IPEA:ABPO12_PAPEL12|Expedição de papelão ondulado (Brasil)|Brazil corrugated box shipments|t|M|pct|up
IPEA:PIMPFN12_QIEMNNAS12|Produção industrial: extrativa (Brasil)|Brazil industrial output: mining|índice|M|pct|up
CFTC:088691.NET_MM|Ouro: posição líquida managed money|Gold: net managed-money position|contratos|W|diff|none
FRED:CSUSHPINSA|Preços de casas Case-Shiller (EUA)|US Case-Shiller home prices|índice|M|pct|up
FRED:EXHOSLUSM495S|Vendas de casas usadas (EUA)|US existing home sales (SAAR)|unid.|M|pct|up
FRED:MSACSR|Meses de estoque de casas novas (EUA)|US months' supply of new homes|meses|M|pct|none
FRED:RRVRUSQ156N|Vacância de aluguel (EUA)|US rental vacancy rate|%|Q|pp|down
FRED:RHVRUSQ156N|Vacância de casas próprias (EUA)|US homeowner vacancy rate|%|Q|pp|down
FRED:COMREPUSQ159N|Preços de imóveis comerciais (EUA, a/a)|US commercial property prices (YoY)|%|Q|pp|up
FRED:MSPUS|Preço mediano de casas (EUA)|US median home price|US$|Q|pct|up
FRED:TLCOMCONS|Construção comercial (EUA)|US commercial construction spending|US$ mi|M|pct|up
FRED:TLOFCONS|Construção de escritórios (EUA)|US office construction spending|US$ mi|M|pct|up
FRED:CUSR0000SEHA|CPI aluguel residencial (EUA)|US CPI: rent of primary residence|índice|M|pct|down
BIS:WS_SPP.Q.BR.R.628|Preço real de imóveis residenciais (Brasil, BIS)|Brazil real house prices (BIS)|índice|Q|pct|up
SGS:21340|Índice de garantias de imóveis IVG-R (Brasil)|Brazil house collateral value index IVG-R|índice|M|pct|up
FRED:PCU334413334413|PPI semicondutores (EUA)|US PPI: semiconductors|índice|M|pct|none
FRED:IPG3344S|Produção: semicondutores (EUA)|US industrial output: semiconductors|índice|M|pct|up
FRED:CAPUTLG3344S|Utilização: semicondutores (EUA)|US capacity utilization: semiconductors|%|M|pp|up
FRED:A34SNO|Pedidos: computadores e eletrônicos (EUA)|US orders: computers and electronics|US$ mi|M|pct|up
FRED:IPG3341S|Produção: computadores (EUA)|US industrial output: computers|índice|M|pct|up
FRED:PCU518210518210|PPI data centers e hospedagem (EUA)|US PPI: data processing and hosting|índice|M|pct|none
FRED:CES6054150001|Emprego: serviços de TI (EUA)|US employment: computer systems design|mil|M|pct|up
FRED:Y033RC1Q027SBEA|Investimento em equipamentos (EUA)|US business investment: equipment|US$ bi|Q|pct|up
FRED:B985RC1Q027SBEA|Investimento em software (EUA)|US business investment: software|US$ bi|Q|pct|up
FRED:Y694RC1Q027SBEA|Pesquisa e desenvolvimento no PIB (EUA)|US GDP: research and development|US$ bi|Q|pct|up
YF:SMH|ETF semicondutores (SMH)|Semiconductor ETF (SMH)|US$|D|pct|up
FRED:APU000072610|Eletricidade residencial (EUA)|US electricity average price|US$/kWh|M|pct|down
FRED:IPUTIL|Produção: utilidades (EUA)|US industrial output: utilities|índice|M|pct|up
FRED:IPG2211S|Produção: energia elétrica (EUA)|US industrial output: electric power|índice|M|pct|up
FRED:CUSR0000SEHF01|CPI eletricidade (EUA)|US CPI: electricity|índice|M|pct|down
FRED:CUSR0000SEHF02|CPI gás encanado (EUA)|US CPI: utility gas|índice|M|pct|down
SGS:1406|Consumo de energia elétrica (Brasil)|Brazil electricity consumption|GWh|M|pct|up
FRED:BAMLH0A0HYM2|Spread high yield (EUA)|US high-yield OAS|%|D|pp|down
FRED:BAMLH0A1HYBB|Spread high yield BB (EUA)|US high-yield BB OAS|%|D|pp|down
FRED:BAMLH0A3HYC|Spread high yield CCC (EUA)|US high-yield CCC OAS|%|D|pp|down
FRED:BAMLC0A0CM|Spread grau de investimento (EUA)|US investment-grade OAS|%|D|pp|down
FRED:BAMLC0A4CBBB|Spread BBB (EUA)|US BBB OAS|%|D|pp|down
FRED:BAMLHE00EHYIOAS|Spread high yield (Europa)|Euro high-yield OAS|%|D|pp|down
FRED:BAMLEMCBPIOAS|Spread corporativo emergente|EM corporate OAS|%|D|pp|down
FRED:BAMLH0A0HYM2EY|Rendimento high yield (EUA)|US high-yield effective yield|%|D|pp|down
FRED:AAA10Y|Spread Moody's Aaa – 10a|Moody's Aaa – 10y spread|pp|D|pp|down
FRED:BAA10Y|Spread Moody's Baa – 10a|Moody's Baa – 10y spread|pp|D|pp|down
FRED:PAYEMS|Emprego não agrícola (EUA)|US nonfarm payrolls|mil|M|diff|up
FRED:UNRATE|Desemprego (EUA)|US unemployment rate|%|M|pp|down
FRED:CPIAUCSL|CPI (EUA)|US CPI|índice|M|pct|down
FRED:PCEPILFE|Núcleo do PCE (EUA)|US core PCE price index|índice|M|pct|down
FRED:GDPC1|PIB real (EUA)|US real GDP|US$ bi 2017|Q|pct|up
FRED:ICSA|Pedidos de seguro-desemprego (EUA)|US initial jobless claims|pedidos|W|pct|down
FRED:JTSJOL|Vagas abertas JOLTS (EUA)|US job openings (JOLTS)|mil|M|pct|up
FRED:MICH|Inflação esperada 1a Michigan|U. Michigan 1y inflation expectation|%|M|pp|down
FRED:EXPINF1YR|Inflação esperada 1a (Fed Cleveland)|Cleveland Fed 1y expected inflation|%|M|pp|down
FRED:FEDFUNDS|Fed funds efetiva|Effective fed funds rate|%|M|pp|none
FRED:USEPUINDXD|Incerteza de política econômica (EUA)|US economic policy uncertainty|índice|D|pct|down
FRED:MTSDS133FMS|Resultado fiscal federal (EUA)|US federal surplus/deficit|US$ mi|M|diff|up
FRED:GFDEBTN|Dívida federal (EUA)|US federal debt|US$ mi|Q|pct|down
SGS:24364|IBC-Br dessazonalizado|IBC-Br, s.a.|índice|M|pct|up
SGS:433|IPCA mensal|IPCA m/m|% a.m.|M|pp|down
SGS:13522|IPCA 12 meses|IPCA 12 months|%|M|pp|down
SGS:432|Selic meta|Selic target|% a.a.|D|pp|none
SGS:24369|Desocupação PNAD (Brasil)|Brazil unemployment (PNAD)|%|M|pp|down
SGS:22707|Balança comercial (Brasil, BP)|Brazil trade balance (BoP)|US$ mi|M|diff|up
SGS:23079|Transações correntes 12m (Brasil)|Brazil current account 12m|% PIB|M|pp|up
SGS:13762|Dívida bruta do governo geral (Brasil)|Brazil general government gross debt|% PIB|M|pp|down
SGS:4513|Dívida líquida do setor público (Brasil)|Brazil public sector net debt|% PIB|M|pp|down
SGS:5793|NFSP primário 12m (+ = déficit)|Brazil primary borrowing 12m (+ = deficit)|% PIB|M|pp|down
SGS:28763|Estoque de emprego formal (Brasil)|Brazil formal employment stock|pessoas|M|pct|up
SGS:189|IGP-M mensal|IGP-M m/m|% a.m.|M|pp|down
ESTAT:UNE_RT_M.M.SA.TOTAL.PC_ACT.T.EA21|Desemprego (zona do euro)|Euro area unemployment|%|M|pp|down
ESTAT:STS_INPR_M.M.PRD.B-D.SCA.I21.EA20|Produção industrial (zona do euro)|Euro area industrial production|índice|M|pct|up
OECD:CLI.G20.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: G20|OECD leading indicator: G20|índice|M|diff|up
OECD:CLI.BRA.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: Brasil|OECD leading indicator: Brazil|índice|M|diff|up
OECD:CLI.GBR.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: Reino Unido|OECD leading indicator: United Kingdom|índice|M|diff|up
OECD:CLI.JPN.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: Japão|OECD leading indicator: Japan|índice|M|diff|up
OECD:CLI.CHN.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: China|OECD leading indicator: China|índice|M|diff|up
OECD:CLI.MEX.M.LI.IX._Z.AA.IX._Z.H|Indicador antecedente OCDE: México|OECD leading indicator: Mexico|índice|M|diff|up
BIS:WS_CBPOL.D.BR|Taxa básica (BIS, Brasil)|Policy rate, Brazil (BIS)|%|D|pp|none
BIS:WS_CBPOL.D.GB|Taxa básica (BIS, Reino Unido)|Policy rate, United Kingdom (BIS)|%|D|pp|none
BIS:WS_CBPOL.D.JP|Taxa básica (BIS, Japão)|Policy rate, Japan (BIS)|%|D|pp|none
BIS:WS_CBPOL.D.XM|Taxa básica (BIS, zona do euro)|Policy rate, euro area (BIS)|%|D|pp|none
BIS:WS_CBPOL.D.CN|Taxa básica (BIS, China)|Policy rate, China (BIS)|%|D|pp|none
BIS:WS_CBPOL.D.MX|Taxa básica (BIS, México)|Policy rate, Mexico (BIS)|%|D|pp|none
DBN:ECB.BLS.Q.U2.ALL.O.E.Z.B3.ST.S.WFNET|BCE BLS: aperto do crédito a empresas|ECB BLS: credit standards, enterprises (net)|%|Q|pp|down
DBN:ECB.SPF.Q.U2.HICP.POINT.LT.Q.AVG|BCE SPF: inflação de longo prazo|ECB SPF: long-term inflation|%|Q|pp|none
YF:^GSPC|S&P 500|S&P 500|pts|D|pct|up
YF:^BVSP|Ibovespa|Ibovespa|pts|D|pct|up
FRED:VIXCLS|VIX|VIX|pts|D|diff|down
FRED:CP|Lucro das empresas após impostos (EUA)|US corporate profits after tax|US$ bi|Q|pct|up
CFTC:13874A.NET_LEV|E-mini S&P: posição líquida alavancados|E-mini S&P: net leveraged funds|contratos|W|diff|none
FRED:DGS2|Treasury 2 anos|2-year Treasury|%|D|pp|none
FRED:DGS10|Treasury 10 anos|10-year Treasury|%|D|pp|none
FRED:DGS30|Treasury 30 anos|30-year Treasury|%|D|pp|none
FRED:T10Y2Y|Inclinação 10a–2a|10y–2y slope|pp|D|pp|none
FRED:DFII10|Juro real 10 anos (TIPS)|10-year real yield (TIPS)|%|D|pp|none
FRED:T10YIE|Inflação implícita 10 anos|10-year breakeven|%|D|pp|none
FRED:T5YIFR|Inflação implícita 5a5a|5y5y forward breakeven|%|D|pp|none
FRED:DTWEXBGS|Dólar amplo (Fed)|Broad dollar index (Fed)|índice|D|pct|none
FRED:DEXBZUS|Real por dólar (Fed H.10)|Brazilian real per dollar (Fed H.10)|R$/US$|D|pct|none
CFTC:102741.NET_NONCOMM|Real: posição líquida especulativa|Brazilian real: net speculative position|contratos|W|diff|none
FRED:SOFR|SOFR|SOFR|%|D|pp|none
FRED:RRPONTSYD|Reverse repo overnight|Overnight reverse repo|US$ bi|D|diff|none
FRED:WALCL|Ativos do Fed|Fed total assets|US$ mi|W|pct|none
FRED:WRESBAL|Reservas bancárias no Fed|Fed reserve balances|US$ mi|W|pct|none
FRED:WTREGEN|Conta do Tesouro (TGA)|Treasury General Account|US$ mi|W|pct|none
"""
SERIES: dict[str, dict] = {}
for _l in _SERIES.strip().splitlines():
    _p = _l.split("|")
    SERIES[_p[0]] = {"id": _p[0], "pt": _p[1], "en": _p[2], "unit": _p[3], "freq": _p[4], "kind": _p[5], "good": _p[6]}
UNIT_EN = {"índice": "index", "mil": "k", "mi un.": "m units", "unid.": "units", "mil un.": "k units", "razão": "ratio", "mil t": "kt", "% pop.": "% of pop.",
           "por 100 hab.": "per 100", "US$ mi": "US$ m", "US$ bi": "US$ bn", "R$ mi": "BRL m", "US$/barril": "US$/bbl", "US$/galão": "US$/gal", "mil barris": "kbbl",
           "mil b/d": "kb/d", "mi boe/d": "mboe/d", "contratos": "contracts", "% a.a.": "% p.a.", "% a.m.": "% m/m", "% PIB": "% of GDP", "vagões": "carloads",
           "mil milhas": "k miles", "meses": "months", "pedidos": "claims", "pessoas": "people", "pts": "pts", "MWmed": "MWavg", "US$ bi 2017": "US$ bn 2017"}

# Derived series: id -> inputs, formula note. CRACK:321 = (2·gasoline + heating oil)·42/3 − WTI.
DERIVED = {"CRACK:321": (("FRED:DGASNYH", "FRED:DHOILNYH", "FRED:DCOILWTICO"),
                         "(2·DGASNYH·42 + DHOILNYH·42)/3 − DCOILWTICO (FRED)")}

PUBLIC_PREFIXES = {"SGS", "FRED", "IPEA", "IMF", "PTAX", "ECB", "WB", "DBN", "ESTAT", "OECD", "BIS", "BLS", "BEA", "EIA", "FISCAL", "CFTC", "YF", "CRACK"}


def fold(s: str | None) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if not unicodedata.combining(c)).lower()


NODES: dict[str, dict] = {}


def _n(nid: str, parent: str | None, pt: str, en: str, words: str = "", br: str = "", us: str = "", br_ind: str = "", us_ind: str = "", series: str = "",
       events: str = "", aliases: str = "", links: str = "") -> None:
    NODES[nid] = {"id": nid, "pt": pt, "en": en, "parent": parent, "words": [w.strip() for w in words.split(";") if w.strip()],
                  "br": br.split(), "us": us.split(), "br_ind": [x.strip() for x in br_ind.split(";") if x.strip()],
                  "us_ind": [x.strip() for x in us_ind.split(";") if x.strip()], "series": series.split(),
                  "events": events, "aliases": aliases.split(), "links": [x.strip() for x in links.split(";") if x.strip()]}


_n("eq", None, "Ações/Indústria", "Equity/Industry", aliases="EQUITY INDUSTRY INDUSTRIES", links="SETOR;GICS;GEQS;COMP")
# ---- communications
_n("comm", "eq", "Comunicações", "Communications", aliases="COMMUNICATIONS COMUNICACOES TMT")
_n("telecom", "comm", "Operadoras de telecom", "Telecom Carriers",
   "telecom*;5g;6g;operadora*;banda larga;broadband;fibra optica;fiber network;anatel;fcc;spectrum;wireless carrier*;espectro;mobile operator*;tim brasil;claro brasil;telefonica;verizon;t-mobile;at&t",
   "VIVT3 TIMS3 FIQE3 DESK3", "VZ T TMUS", "Major Telecommunications;Wireless Telecommunications", "Major Telecommunications;Wireless Telecommunications",
   "BLS:CUUR0000SEED03 FRED:CES5051700001 WB:IT.CEL.SETS.P2.BRA WB:IT.NET.USER.ZS.BRA", aliases="CARRIERS")
_n("cable_sat", "comm", "Cabo e satélite", "Cable & Satellite", "cable tv;pay tv;tv paga;satellite internet;starlink;low.?earth orbit;comcast;charter;directv", "", "CMCSA CHTR", "",
   "Cable/Satellite TV;Specialty Telecommunications")
_n("media_ent", "comm", "Mídia e entretenimento", "Media & Entertainment", "streaming;box office;disney;netflix;paramount;warner bros;hollywood;film studio*;music label*;bilheteria;spotify",
   "", "DIS NFLX LYV", "", "Movies/Entertainment;Broadcasting")
_n("internet_media", "comm", "Mídia na internet", "Internet Media", "google;alphabet;meta platforms;facebook;instagram;tiktok;reddit;search engine*;social media;rede social;redes sociais;youtube",
   "", "GOOGL META RDDT", "", "Internet Software/Services", "FRED:CUSR0000SEEE")
_n("advertising", "comm", "Publicidade", "Advertising & Marketing", "advertising;ad spend*;ad market;publicidade;agencia de publicidade;omnicom;wpp;publicis", "CASH3", "OMC", "Advertising/Marketing Services",
   "Advertising/Marketing Services")
# ---- consumer discretionary
_n("disc", "eq", "Consumo discricionário", "Consumer Discretionary", aliases="DISCRETIONARY CONSUMO", series="FRED:UMCSENT FRED:PCEDG FRED:PSAVERT SGS:20714 SGS:21112 SGS:4393",
   events=r"retail sales|varejo|consumer (confidence|sentiment)|personal (income|spending)|pmc")
_n("autos", "disc", "Automóveis", "Automobiles",
   "automaker*;car sales;auto sales;vehicle sales;montadora*;automotiv*;emplacamento*;anfavea;fenabrave;dealership*;auto parts;autopeca*;general motors;ford motor;toyota;volkswagen;stellantis;byd;tesla",
   "POMO3 RAPT3 MYPK3 LEVE3 FRAS3", "TSLA GM F", "Motor Vehicles;Auto Parts: OEM;Trucks/Construction/Farm Machinery", "Motor Vehicles;Auto Parts: OEM",
   "FRED:TOTALSA FRED:AISRSA FRED:HTRUCKSSAAR FRED:CUSR0000SETA01 FRED:CUSR0000SETA02 SGS:1378 SGS:1373 SGS:7384 IPEA:ANFAVE12_QCAMINM12 IPEA:FENABRAVE12_VENDVETOT12",
   r"vehicle sales|auto sales|anfavea|fenabrave", "AUTO CARS VEICULOS")
_n("ev", "autos", "Veículos elétricos", "Electric Vehicles", "electric vehicle*;electric car*;ev;evs;battery.electric;plug.in hybrid;charging network;charging station*;robotaxi;carro eletrico;carros eletricos;veiculo eletrico;veiculos eletricos;eletropost*;electric truck*;electric bus*;gigafactory",
   "", "TSLA RIVN LCID", "", "", "YF:LIT", aliases="EVS EVO")
_n("ecommerce_retail", "disc", "Varejo e e-commerce", "Retail & E-commerce", "retailer*;e-commerce;ecommerce;online retail;department store*;varejo;varejista*;black friday;holiday sales;amazon;walmart;target corp;home depot;lowe's;best buy;mercado livre;magazine luiza;shopee;shein;temu;kohl's;macy's",
   "MGLU3 BHIA3 AMER3 LJQQ3", "AMZN MELI HD LOW BBY", "Department Stores;Internet Retail;Electronics/Appliance Stores", "Internet Retail;Department Stores;Home Improvement Chains;Discount Stores",
   "FRED:RSAFS FRED:ECOMPCTSA SGS:1455 SGS:28473", r"retail sales|varejo|pmc", "RETAIL VAREJO")
_n("apparel", "disc", "Vestuário e calçados", "Apparel & Footwear", "apparel;footwear;fashion;sneaker*;luxury goods;vestuario;calcado*;moda;nike;lululemon;adidas;zara;inditex;lvmh;lojas renner;arezzo",
   "LREN3 CEAB3 AZZA3 VULC3 GRND3 ALPA3 VIVA3 SBFG3", "NKE LULU RL TJX ROST", "Apparel/Footwear;Apparel/Footwear Retail", "Apparel/Footwear;Apparel/Footwear Retail")
_n("homebuilders", "disc", "Construtoras residenciais", "Homebuilders", "homebuilder*;housing starts;new home sales;building permit*;home construction;construtora*;incorporadora*;minha casa minha vida;single.family;lancamentos imobiliarios",
   "CYRE3 EZTC3 MRVE3 DIRR3 CURY3 TEND3 TRIS3", "DHI LEN PHM NVR TOL", "Homebuilding", "Homebuilding", "FRED:HOUST FRED:PERMIT FRED:HSN1F FRED:MSACSR IPEA:FGV12_ICSTCA12 FRED:MORTGAGE30US",
   r"housing starts|building permits|new home sales|incc", "HOMES CONSTRUTORAS")
_n("restaurants_lodging", "disc", "Restaurantes e hotéis", "Restaurants & Lodging", "restaurant*;fast.food;hotel*;lodging;hospitality;cruise line*;airbnb;mcdonald's;starbucks;chipotle;marriott;hilton;restaurante*;hotelaria;turismo",
   "MEAL3", "MCD SBUX CMG MAR HLT", "Restaurants", "Restaurants;Hotels/Resorts/Cruise lines", "FRED:RSFSDP")
_n("gaming_leisure", "disc", "Jogos e lazer", "Gaming & Leisure", "casino*;sports betting;gambling;video game*;fitness;academia*;apostas esportivas;bets;loteria*;theme park*;cvc corp", "CVCB3 SMFT3", "LVS MGM FLUT", "", "Casinos/Gaming;Recreational Products")
_n("education", "disc", "Educação", "Education", "higher education;university enrollment;student loan*;ensino superior;fies;prouni;educacional;edtech;cogna;yduqs", "COGN3 YDUQ3 ANIM3 SEER3 CSED3", "LOPE STRA")
# ---- consumer staples
_n("stap", "eq", "Consumo básico", "Consumer Staples", aliases="STAPLES", series="FRED:CPIUFDSL FRED:WPU02 SGS:13522", events=r"\bcpi\b|ipca|food prices")
_n("food", "stap", "Alimentos", "Packaged Food", "packaged food;food maker*;snack*;cereal maker*;food company;alimentos processados;kraft heinz;pepsico;mondelez;nestle;general mills;conagra;smucker;m. dias branco;food prices;preco dos alimentos",
   "MDIA3 CAML3 JALL3", "PEP MDLZ KHC GIS", "Food: Specialty/Candy", "Food: Specialty/Candy;Food: Major Diversified", "FRED:CPIUFDSL FRED:WPU02 IPEA:PIMPFN12_QIIGNNAS112")
_n("protein", "stap", "Proteínas", "Meat & Protein", "beef;cattle;poultry;chicken export*;pork;meatpack*;livestock;carne bovina;carne suina;carne de frango;frango;suino*;boi gordo;frigorifico*;abate;arroba;jbs;marfrig;minerva;brf;tyson;gripe aviaria;avian flu",
   "MBRF3 BEEF3", "TSN JBS PPC", "Food: Meat/Fish/Dairy", "Food: Meat/Fish/Dairy", "YF:LE=F FRED:PBEEFUSDM FRED:APU0000703112 IPEA:ABATE12_ABPEBV12 IPEA:ABATE12_ABPEFR12", aliases="MEAT CARNES")
_n("beverages", "stap", "Bebidas", "Beverages", "beverage*;beer;brewer*;soft drink*;wine;spirits;cerveja*;bebida*;coca-cola;ambev;heineken;constellation brands;energy drink*", "ABEV3", "KO MNST STZ KDP", "Beverages: Alcoholic",
   "Beverages: Non-Alcoholic;Beverages: Alcoholic")
_n("household_personal", "stap", "Higiene e cosméticos", "Household & Personal Care", "cosmetic*;beauty brand*;personal care;household products;procter & gamble;colgate;estee lauder;l'oreal;natura;higiene pessoal;perfumaria", "NATU3", "PG CL KMB EL",
   "Household/Personal Care", "Household/Personal Care")
_n("tobacco", "stap", "Tabaco", "Tobacco", "tobacco;cigarette*;nicotine;vaping;vape;cigarro*;philip morris;altria;souza cruz", "", "PM MO", "", "Tobacco")
_n("food_retail_drug", "stap", "Supermercados e farmácias", "Food Retail & Drugstores", "grocer*;supermarket*;drugstore*;pharmacy chain*;supermercado*;atacarejo;farmacia*;drogaria*;kroger;albertsons;costco;walgreens;cvs;assai;carrefour;grupo mateus;raia drogasil",
   "ASAI3 GMAT3 PCAR3 RADL3 PGMN3 PNVL3", "KR WMT COST CVS ACI", "Food Retail;Drugstore Chains", "Food Retail;Drugstore Chains", "FRED:MRTSSM4451USS FRED:RSGCS FRED:CPIUFDSL", aliases="GROCERY")
_n("agri", "stap", "Agronegócio", "Agriculture", "agricultur*;soybean*;corn;wheat;coffee;sugar;cotton;crop*;harvest;farm income;farmland;grain*;agronegocio;agropecuari*;soja;milho;trigo;cafe;acucar;algodao;safra;plano safra;conab;usda;ethanol;cultivo;credito rural",
   "SLCE3 SOJA3 CAML3 AGXY3 TTEN3", "ADM BG AGRO CTVA", "Agricultural Commodities/Milling", "Agricultural Commodities/Milling",
   "YF:ZS=F YF:ZC=F YF:KC=F YF:SB=F FRED:PSOYBUSDM FRED:PMAIZMTUSDM FRED:PWHEAMTUSDM CFTC:005602.NET_MM FRED:PCOFFOTMUSDM FRED:PSUGAISAUSDM",
   r"wasde|crop|safra|conab|grain stocks", "AGRO AGRICULTURE", "ALT COMEX;GLCO")
# ---- energy
_n("energy", "eq", "Energia", "Energy", "energy market*;energy sector;setor energetico;energy demand;energy security;iea;eia", aliases="ENERGIA", series="YF:XLE",
   events=r"crude oil|natural gas storage|opec|eia|rig count|petr[oó]leo|gasoline")
_n("ogc", "energy", "Petróleo, gás e carvão", "Oil, Gas & Coal", "oil price*;crude;opec*;petroleum;hydrocarbon*;fossil fuel*;petroleo;oleo e gas;pre-sal;petrobras;anp;brent;wti;barril;barrel*", aliases="OIL PETROLEO",
   series="YF:CL=F YF:BZ=F CFTC:067651.NET_MM", links="COMM;ALT ANP")
_n("cong", "ogc", "Petróleo e gás natural", "Crude Oil & Natural Gas", "crude oil;natural gas;oil and gas;gas natural;oil output;oil production;opec*;shale;permian", "PETR4 PRIO3 RECV3 BRAV3", "COP FANG EQT EXE", "Integrated Oil;Oil & Gas Production",
   "Oil & Gas Production", "YF:CL=F YF:BZ=F YF:NG=F YF:TTF=F FRED:DCOILWTICO FRED:DHHNGSP EIA:CRUDESTOCKS")
_n("cop", "ogc", "Produção de petróleo", "Crude Oil Production", "oil producer*;oil field;oilfield discovery;offshore oil;upstream;e&p;shale oil;permian;bacia de santos;bacia de campos;pre-sal;producao de petroleo;boe/d;drilling permit*",
   "PRIO3 BRAV3 RECV3 PETR4", "COP FANG MUR EOG DVN OXY", "Oil & Gas Production", "Oil & Gas Production", "FRED:DCOILWTICO FRED:DCOILBRENTEU IPEA:ANP12_PDPET12 EIA:CRUDEPROD FRED:IPN213111S")
_n("ioil", "ogc", "Petroleiras integradas", "Integrated Oils", "exxon*;chevron;shell plc;bp;totalenergies;equinor;petrobras;saudi aramco;eni;integrated oil;oil major*;supermajor*", "PETR4 PETR3", "XOM CVX SHEL PBR BP TTE", "Integrated Oil", "Integrated Oil",
   "YF:BZ=F YF:CL=F YF:XLE IPEA:ANP12_PDPET12")
_n("lng", "ogc", "Gás natural liquefeito", "Liquefied Natural Gas", "lng;liquefied natural gas;gnl;gas natural liquefeito;regasif*;cheniere;venture global", "", "LNG VG NFE", "", "",
   "FRED:PNGASJPUSDM FRED:PNGASEUUSDM YF:TTF=F YF:NG=F FRED:DHHNGSP")
_n("mid", "ogc", "Midstream – óleo e gás", "Midstream - Oil & Gas", "pipeline*;midstream;gasoduto*;oleoduto*;transportadora de gas;nts;gas transport;kinder morgan;enbridge;oneok", "", "WMB KMI ET OKE TRGP EPD", "", "Oil & Gas Pipelines", "YF:NG=F EIA:NGSTORAGE")
_n("ngp", "ogc", "Produção de gás natural", "Natural Gas Production", "natural gas;gas producer*;shale gas;marcellus;haynesville;gas natural;henry hub;gas storage;producao de gas", "ENEV3", "EQT AR RRC CNX EXE", "", "", "YF:NG=F FRED:DHHNGSP EIA:NGSTORAGE IPEA:ANP12_PDGASN12 FRED:PNGASEUUSDM")
_n("ogs", "ogc", "Serviços de petróleo e gás", "Oil & Gas Services", "oilfield services;oil services;drilling rig*;rig count;offshore drill*;sonda*;schlumberger;slb;halliburton;baker hughes;subsea;fpso", "OSXB3", "SLB HAL BKR FTI NOV", "Oilfield Services/Equipment",
   "Oilfield Services/Equipment;Contract Drilling", "FRED:IPN213111S YF:CL=F")
_n("ref", "ogc", "Refino e distribuição", "Refining & Marketing", "refiner*;refining;gasoline price*;diesel;jet fuel;fuel price*;crack spread;refinaria*;gasolina;distribuidora de combustiveis;combustive*;vibra energia;ipiranga;raizen;marathon petroleum;valero",
   "VBBR3 UGPA3 CSAN3", "MPC PSX VLO DINO", "", "Oil Refining/Marketing", "CRACK:321 FRED:DGASNYH FRED:DHOILNYH FRED:DJFUELUSGULF FRED:GASREGW FRED:GASDESW FRED:CAPUTLG324S IPEA:PIMPFN12_QIIGNNAS1012 EIA:REFUTIL")
_n("coal", "ogc", "Carvão", "Coal", "coal;coal mine*;coal plant*;carvao mineral;usina a carvao;peabody;metallurgical coal;thermal coal", "", "BTU HCC CNR ARLP", "", "Coal", "FRED:PCOALAUUSDM")
_n("renew", "energy", "Energia renovável", "Renewable Energy", "renewable*;clean energy;energy transition;renovave*;energia limpa;transicao energetica;decarboni*;descarboniza*;green energy", "AURE3", "NEE CWEN BEP", "Alternative Power Generation",
   "Alternative Power Generation", "YF:ICLN YF:TAN WB:EG.ELC.RNEW.ZS.BRA", aliases="RENEWABLE RENEWABLES RENOVAVEIS", links="BNEF")
_n("bio", "renew", "Biocombustíveis", "Biofuels", "biofuel*;ethanol;biodiesel;renewable diesel;sustainable aviation fuel;saf;biogas;biomethane;renewable natural gas;biocombustive*;etanol;biometano;renovabio;cbio;cbios",
   "SMTO3 JALL3 CSAN3", "REX GEVO GPRE DAR", "", "", "YF:SB=F YF:ZC=F IPEA:PIMPFN12_QIIGNNAS1012", aliases="BIOFUELS")
_n("solar", "renew", "Equipamentos de energia solar", "Solar Energy Equipment", "solar;photovoltaic*;pv module*;pv;polysilicon;inverter*;fotovoltaic*;energia solar;geracao distribuida;agrivoltaic*;perovskite;first solar;enphase", "", "FSLR ENPH NXT RUN SEDG", "", "", "YF:TAN IPEA:ONS12_SOL12")
_n("wind", "renew", "Equipamentos de energia eólica", "Wind Energy Equipment", "wind farm*;wind power;offshore wind;onshore wind;wind turbine*;eolica*;eolico*;parque eolico;aerogerador*;vestas;siemens gamesa;orsted", "AERI3 AURE3", "GEV", "", "", "IPEA:ONS12_EOL12 YF:ICLN")
_n("storage", "renew", "Baterias e armazenamento", "Batteries & Storage", "battery storage;energy storage;bess;grid.scale batter*;lithium;batteries;baterias;bateria;armazenamento de energia;pumped hydro;sodium.ion;solid.state batter*;catl;fluence", "", "FLNC EOSE QS ALB SQM", "", "", "YF:LIT", aliases="BATTERIES BATERIAS")
_n("hydrogen", "renew", "Hidrogênio e CCUS", "Hydrogen & CCUS", "hydrogen;electroly*;fuel cell*;hidrogenio;carbon capture;ccs;ccus;captura de carbono;green ammonia;amonia verde;e.methanol;direct air capture", "", "PLUG BE BLDP APD", "", "", "YF:ICLN", aliases="H2")
_n("nuclear", "renew", "Nuclear", "Nuclear", "nuclear;reactor*;uranium;smr;small modular reactor*;uranio;angra 3;fusion power;enrichment", "", "CEG VST CCJ OKLO LEU", "", "", "YF:URA")
_n("carbon", "renew", "Carbono e clima", "Carbon & Climate", "carbon market*;carbon credit*;carbon pric*;emissions trading;net.zero;climate finance;climate policy;cop31;cop30;emission*;greenhouse gas*;credito* de carbono;mercado de carbono;mudanca climatica;clima;cbam;methane",
   "", "", "", "", "YF:KRBN", aliases="CLIMATE CLIMA")
# ---- financials
_n("fin", "eq", "Finanças", "Financials", aliases="FINANCIALS FINANCAS", series="FRED:NFCI FRED:STLFSI4 SGS:20539", events=r"loan officer|credit|cr[eé]dito|bank lending|stress test")
_n("banks", "fin", "Bancos", "Banks", "bank;banks;banking;lender*;deposits;net interest;loan growth;bancos;bancario;inadimplencia;spread bancario;basileia;basel;stress test;capital requirement*;fdic;occ;jpmorgan;bank of america;wells fargo;citigroup;itau;bradesco;santander;nubank;regional bank*",
   "ITUB4 BBDC4 BBAS3 SANB11 BPAC11 ABCB4 BMGB4 BRSR6 PINE4", "JPM BAC WFC C USB PNC GS MS", "Major Banks;Regional Banks", "Major Banks;Regional Banks",
   "SGS:21082 SGS:21084 SGS:21086 SGS:21112 SGS:20786 SGS:20714 SGS:20539 FRED:DRTSCILM FRED:DRALACBS FRED:DRCRELEXFACBS FRED:TOTCI FRED:TOTBKCR FRED:DPSACBW027SBOG BIS:WS_CREDIT_GAP.Q.BR.P.A.C",
   r"loan officer|credit|cr[eé]dito|bank lending|basel|stress test", "BANCOS BANKING", "CRED;SI")
_n("payments", "fin", "Meios de pagamento", "Payments & Fintech", "payment*;card network*;interchange;stablecoin*;digital wallet*;fintech*;pix;drex;meios de pagamento;adquirencia;maquininha*;visa inc;mastercard;paypal;stripe;block inc;stoneco;pagseguro;buy now pay later;bnpl",
   "", "V MA PYPL PAGS STNE XYZ FISV GPN", "", "", "SGS:21129 FRED:DRCCLACBS")
_n("insurance", "fin", "Seguros", "Insurance", "insurer*;insurance;reinsur*;premium growth;catastrophe loss*;seguro;seguros;seguradora*;resseguro*;previdencia privada;susep;allstate;bb seguridade;porto seguro", "BBSE3 CXSE3 PSSA3 IRBR3 WIZC3", "PGR ALL CB MET TRV AIG",
   "Multi-Line Insurance;Property/Casualty Insurance;Specialty Insurance", "Multi-Line Insurance;Property/Casualty Insurance;Life/Health Insurance")
_n("exchanges_am", "fin", "Bolsas e gestoras", "Exchanges & Asset Managers", "asset manager*;stock exchange*;private equity;hedge fund*;fund flows;clearing house;gestora*;fundos de investimento;b3;blackrock;blackstone;kkr;cme group;nasdaq inc;etf provider*;private credit",
   "B3SA3", "CME ICE BLK BX KKR APO", "Investment Managers;Investment Banks/Brokers", "Investment Managers;Investment Banks/Brokers", "YF:^GSPC YF:^BVSP WB:CM.MKT.LCAP.GD.ZS.BRA", aliases="ASSET MANAGERS")
_n("consumer_fin", "fin", "Crédito ao consumidor", "Consumer Finance", "credit card*;consumer credit;consumer loan*;student loan*;auto loan*;payday;cartao de credito;consignado;credito pessoal;capital one;american express;synchrony;cfpb;debt collection;overdraft",
   "BMGB4 AGRO3", "COF SYF AXP ALLY", "", "", "FRED:DRCCLACBS FRED:DRCLACBS FRED:DRTSCLCC FRED:CONSUMER SGS:21129 SGS:21112 SGS:29037 SGS:29265")
# ---- health care
_n("hc", "eq", "Saúde", "Health Care", "health care;healthcare;saude;hospital*;medicare;medicaid;anvisa;fda", aliases="HEALTH SAUDE HEALTHCARE", series="FRED:CPIMEDSL FRED:CES6562000001", events=r"fda|medicare|anvisa|ans\b")
_n("pharma", "hc", "Farmacêuticas", "Pharmaceuticals", "pharma*;drugmaker*;drug price*;drug approval;medicine*;glp-1;obesity drug*;vaccine*;farmaceutic*;medicamento*;genericos;eli lilly;novo nordisk;pfizer;merck;abbvie;hypera;fda approv*",
   "HYPE3 BLAU3 OFSA3", "LLY JNJ MRK PFE ABBV BMY", "Pharmaceuticals: Major", "Pharmaceuticals: Major", "FRED:PCU325412325412 FRED:IPG3254S IPEA:PIMPFN12_QIIGNNAS1212")
_n("biotech", "hc", "Biotecnologia", "Biotechnology", "biotech*;gene therap*;cell therap*;clinical trial*;crispr;oncology;phase 3;phase 2;amgen;gilead;moderna inc;regeneron;vertex;antibody", "BIOM3", "AMGN GILD VRTX REGN MRNA BIIB", "", "Biotechnology")
_n("medtech", "hc", "Equipamentos médicos", "Medical Devices", "medical device*;medtech;diagnostic*;surgical robot*;imaging system*;insulin pump*;equipamento* medico*;medtronic;abbott;stryker;intuitive surgical;boston scientific", "BALM3", "ABT MDT SYK ISRG BSX", "Medical Specialties", "Medical Specialties")
_n("managed_care", "hc", "Planos de saúde", "Managed Care", "health insurer*;medicare advantage;medicaid;health plan*;premium tax credit*;affordable care act;plano de saude;planos de saude;operadora de saude;ans;unitedhealth;humana;cigna;elevance;hapvida;sulamerica;pharmacy benefit", "HAPV3 QUAL3", "UNH ELV CI HUM CNC",
   "Managed Health Care", "Managed Health Care", "FRED:CPIMEDSL WB:SH.XPD.CHEX.GD.ZS.BRA")
_n("providers", "hc", "Hospitais e laboratórios", "Providers & Labs", "hospital*;health system*;nursing home*;physician group*;laborator*;diagnostico*;rede d'or;fleury;dasa;hca;tenet;quest diagnostics", "RDOR3 FLRY3 DASA3 MATD3 AALR3", "HCA THC LH DGX", "Hospital/Nursing Management;Medical/Nursing Services",
   "Hospital/Nursing Management;Medical/Nursing Services", "FRED:PCU62216221 FRED:CUSR0000SEMD FRED:CES6562000001")
_n("hc_dist", "hc", "Distribuição médica", "Medical Distribution", "drug distributor*;medical distributor*;mckesson;cencora;cardinal health;distribuidora de medicamentos;profarma;viveo", "PFRM3 VVEO3 DMVF3", "MCK COR CAH", "Medical Distributors", "Medical Distributors")
# ---- industrials
_n("indu", "eq", "Indústria", "Industrials", aliases="INDUSTRIALS INDUSTRIA", series="FRED:INDPRO FRED:IPMAN FRED:TCU SGS:28503 IPEA:CNI12_NUCAP12 IPEA:CE12_CUTIND12",
   events=r"industrial production|produ[cç][aã]o industrial|\bpmi\b|durable|factory orders|\bism\b")
_n("aerospace_defense", "indu", "Aeroespacial e defesa", "Aerospace & Defense", "aerospace;defense contract*;defence;fighter jet*;missile*;boeing;airbus;lockheed;raytheon;embraer;drone*;military spending;defesa;satellite launch*", "EMBJ3 TASA3", "GE RTX LMT BA NOC GD",
   "Aerospace & Defense", "Aerospace & Defense", "FRED:ADEFNO", aliases="DEFENSE DEFESA")
_n("machinery", "indu", "Máquinas e equipamentos", "Machinery", "manufacturing;factory;machinery;industrial equipment;caterpillar;deere;automation;robotics;reshoring;maquinas e equipamentos;bens de capital;weg;abimaq;industrial output", "WEGE3 ROMI3 TUPY3 KEPL3 SHUL4", "CAT DE CMI PH ETN",
   "Industrial Machinery;Electrical Products;Trucks/Construction/Farm Machinery", "Industrial Machinery;Electrical Products;Trucks/Construction/Farm Machinery", "FRED:IPMAN FRED:DGORDER FRED:NEWORDER FRED:ANDENO FRED:TCU IPEA:CNI12_NUCAP12 IPEA:PIMPFN12_QIIGNNAS1612")
_n("transport", "indu", "Transporte", "Transportation", "transportation;freight;logistics;transporte;frete", series="FRED:TSIFRGHT", aliases="TRANSPORTE")
_n("airlines", "transport", "Companhias aéreas", "Airlines", "airline*;air travel;passenger traffic;jet fuel cost*;companhia aerea;companhias aereas;aviacao;anac;azul linhas;gol linhas;latam airlines;delta air;united airlines", "AZUL3", "DAL UAL LUV AAL", "Airlines", "Airlines", "FRED:AIRRPMTSID11 FRED:DJFUELUSGULF")
_n("rail", "transport", "Ferrovias", "Railroads", "railroad*;rail freight;railway*;intermodal;ferrovia*;ferroviari*;union pacific;csx;norfolk southern;rumo;mrs logistica", "RAIL3", "UNP CSX NSC", "Railroads", "Railroads", "FRED:RAILFRTCARLOADSD11 FRED:RAILFRTINTERMODALD11")
_n("trucking", "transport", "Rodoviário e logística", "Trucking & Logistics", "trucking;truckload;truck driver*;supply chain*;warehous*;parcel;freight rate*;logistica;transporte rodoviario;caminhoneiro*;fedex;ups;jsl;cadeia de suprimentos;last.mile",
   "JSLG3 SIMH3 TGMA3 LOGN3", "ODFL JBHT UPS FDX XPO", "Air Freight/Couriers;Trucking", "Air Freight/Couriers;Trucking", "FRED:FRGSHPUSM649NCIS FRED:TRUCKD11 FRED:TSIFRGHT FRED:HTRUCKSSAAR FRED:GASDESW", aliases="LOGISTICS LOGISTICA")
_n("shipping", "transport", "Navegação", "Shipping", "shipping;container ship*;tanker*;dry bulk;bulker*;freight rate*;suez;red sea;panama canal;strait of hormuz;hormuz;maersk;port of;ports;shipyard*;navio*;porto de;portos;cabotagem;vlcc", "HBSA3", "FRO MATX ZIM STNG",
   "Marine Shipping", "Marine Shipping", "YF:BDRY", links="SHIP;KRNS")
_n("infra", "indu", "Concessões de infraestrutura", "Infrastructure Concessions", "toll road*;concession*;infrastructure auction;airport concession*;pedagio;concessao rodoviaria;concessoes;rodovia*;antt;artesp;leilao de rodovia*;ppp;ecorodovias", "MOTV3 ECOR3 TPIS3", "", "Other Transportation", "")
_n("rental", "indu", "Locação", "Rental & Leasing", "car rental;equipment rental;fleet;locadora*;locacao de veiculos;localiza;movida;united rentals;hertz", "RENT3 MOVI3 VAMO3 MILS3 ARML3", "URI CAR HTZ", "Finance/Rental/Leasing", "")
_n("enc", "indu", "Engenharia e construção", "Engineering & Construction", "construction spending;contractor*;infrastructure project*;data center construction;building project*;engenharia e construcao;obras;construcao civil;quanta services;jacobs;fluor", "", "PWR EME FIX ACM J", "Engineering & Construction", "Engineering & Construction",
   "FRED:TTLCONS FRED:TLCOMCONS FRED:TLOFCONS")
_n("waste", "indu", "Resíduos", "Waste & Environmental", "waste;recycling;landfill*;pfas;residuos;reciclagem;aterro*;saneamento ambiental;waste management;republic services;ambipar", "AMBP3 ORVR3", "WM RSG GFL", "", "Environmental Services")
# ---- materials
_n("mat", "eq", "Materiais", "Materials", aliases="MATERIALS MATERIAIS", series="FRED:IPG325S FRED:IPG331S IPEA:PIMPFN12_QIEMNNAS12")
_n("steel", "mat", "Aço e mineração", "Steel & Mining", "steel;iron ore;mining;miner*;copper;nickel;siderurg*;aco;minerio de ferro;mineracao;mineradora*;vale s.a;vale3;gerdau;usiminas;csn;arcelormittal;nucor;thyssenkrupp;worldsteel;critical mineral*;minerais criticos;rare earth*;terras raras",
   "VALE3 GGBR4 USIM5 CSNA3 CMIN3 GOAU4 FESA4", "NUE STLD FCX SCCO RIO BHP", "Steel;Other Metals/Minerals", "Steel;Other Metals/Minerals",
   "YF:TIO=F YF:HG=F FRED:PIORECRUSDM FRED:PCOPPUSDM FRED:PNICKUSDM FRED:PZINCUSDM FRED:WPU101 FRED:WPU1017 FRED:IPG331S IPEA:IBSIE12_QSCAB12 IPEA:PIMPFN12_QIEMNNAS12", r"steel|iron ore|minera", "MINING ACO MINERACAO STEEL", "ALT COMEX")
_n("aluminum", "mat", "Alumínio", "Aluminum", "alumin*;bauxite;bauxita;alcoa;smelter*", "CBAV3", "AA CENX", "Aluminum", "Aluminum", "YF:ALI=F FRED:PALUMUSDM")
_n("gold", "mat", "Ouro e metais preciosos", "Gold & Precious Metals", "gold price*;gold mine*;bullion;silver;platinum;preco do ouro;newmont;barrick;anglogold;gold reserves", "AURA33", "NEM AU GOLD KGC", "", "Precious Metals", "YF:GC=F CFTC:088691.NET_MM")
_n("paper", "mat", "Papel, celulose e embalagens", "Paper, Pulp & Packaging", "pulp;paper mill*;packaging;containerboard;corrugated;celulose;papel e celulose;embalage*;suzano;klabin;international paper;smurfit", "SUZB3 KLBN11 RANI3", "IP PKG SW AMCR", "Pulp & Paper;Containers/Packaging;Forest Products",
   "Pulp & Paper;Containers/Packaging;Forest Products", "FRED:WPU0911 FRED:IPG322S IPEA:ABPO12_PAPEL12", aliases="PULP CELULOSE")
_n("chemicals", "mat", "Químicos", "Chemicals", "chemical*;petrochemical*;plastics;resin*;ethylene;polyethylene;quimica;petroquimic*;braskem;dow inc;basf;lyondellbasell", "BRKM5 UNIP6 DEXP3", "DOW LYB LIN DD", "Chemicals: Specialty", "Chemicals: Specialty;Chemicals: Major Diversified",
   "FRED:PCU325211325211 FRED:IPG325S", aliases="QUIMICA")
_n("fertilisers", "mat", "Fertilizantes", "Fertilizers", "fertili*;potash;phosphate;urea;ammonia price*;adubo*;potassio;ureia;mosaic;nutrien;cf industries;yara", "FHER3 VITT3", "MOS CF NTR", "Chemicals: Agricultural", "Chemicals: Agricultural", "FRED:PCU325311325311 FRED:PMAIZMTUSDM FRED:PNGASEUUSDM")
_n("cement", "mat", "Cimento e materiais de construção", "Cement & Building Materials", "cement;concrete;aggregates;building materials;cimento;materiais de construcao;votorantim cimentos;holcim;vulcan materials;martin marietta", "ETER3 DXCO3 PTBL3", "VMC MLM CRH", "Construction Materials;Building Products", "Construction Materials;Building Products",
   "FRED:TTLCONS IPEA:FGV12_ICSTCA12")
# ---- real estate
_n("re", "eq", "Imobiliário", "Real Estate", "real estate;property market;mortgage*;home price*;housing market;imobiliari*;imove*;aluguel;credito imobiliario;home sales", aliases="REALESTATE IMOBILIARIO",
   series="FRED:MORTGAGE30US FRED:CSUSHPINSA FRED:EXHOSLUSM495S FRED:MSPUS BIS:WS_SPP.Q.BR.R.628 SGS:21340 FRED:RHVRUSQ156N", events=r"home (sales|price)|housing|mortgage|case.shiller|fipezap")
_n("us_reit", "re", "REITs (EUA)", "US REITs", "reit*;apartment*;multifamily;office vacanc*;warehouse rent*;data center reit*;self.storage;commercial real estate;cmbs;prologis;simon property;equinix;rental market", "", "PLD O SPG EQIX AMT WELL", "", "Real Estate Investment Trusts", "FRED:RRVRUSQ156N FRED:COMREPUSQ159N FRED:TLCOMCONS FRED:TLOFCONS FRED:CUSR0000SEHA FRED:DRCRELEXFACBS",
   aliases="REIT REITS")
_n("br_malls", "re", "Shoppings (Brasil)", "Brazil Malls", "shopping center*;shoppings;abrasce;multiplan;iguatemi;allos", "ALOS3 MULT3 IGTI11", "", "", "", "SGS:1455 SGS:28473")
_n("br_fii", "re", "Fundos imobiliários (Brasil)", "Brazil REITs (FII)", "fundo imobiliario;fundos imobiliarios;fii;fiis;ifix;lajes corporativas;galpoes logisticos", "KNIP11 HGLG11 KNCR11 XPML11 BTLG11 VISC11 HGBS11 XPLG11", "", "", "", "SGS:432 SGS:13522", aliases="FIIS", links="FII;FIIS;FIIM")
_n("developers", "re", "Incorporação e corretagem", "Developers & Brokers", "real estate developer*;property broker*;cbre;jll;alto padrao;jhsf;incorporacao imobiliaria;loteamento*", "JHSF3 CYRE3 LPSB3 LOGG3", "CBRE JLL", "Real Estate Development", "Real Estate Development", "FRED:TLCOMCONS IPEA:FGV12_ICSTCA12")
# ---- technology
_n("tech", "eq", "Tecnologia", "Technology", "artificial intelligence;ai model*;generative ai;inteligencia artificial;openai;anthropic;big tech;data center*;data centers;hyperscaler*", aliases="TECHNOLOGY TECNOLOGIA", series="FRED:Y033RC1Q027SBEA FRED:Y694RC1Q027SBEA FRED:CUSR0000SEEE")
_n("semis", "tech", "Semicondutores", "Semiconductors", "semiconductor*;chip;chips;chipmaker*;gpu;gpus;hbm;dram;nand;wafer*;foundry;foundries;nvidia;amd;intel;tsmc;broadcom;micron;qualcomm;samsung electronics;sk hynix;semicondutor*;chiplet*",
   "", "NVDA AVGO AMD TSM INTC MU QCOM TXN", "", "Semiconductors", "YF:SMH FRED:PCU334413334413 FRED:IPG3344S FRED:CAPUTLG3344S FRED:A34SNO", aliases="SEMI CHIPS SEMICONDUCTORS")
_n("semicap", "tech", "Equipamentos para chips", "Semiconductor Equipment", "euv;lithography;wafer fab equipment;chip equipment;asml;applied materials;lam research;kla corp;advanced packaging;fab equipment;metrology", "", "AMAT LRCX KLAC ASML TER", "", "", "YF:SMH FRED:CAPUTLG3344S")
_n("software", "tech", "Software", "Software", "software;saas;cloud revenue;cloud computing;microsoft;oracle;salesforce;sap;servicenow;adobe;totvs;erp", "TOTS3 LWSA3", "MSFT ORCL CRM ADBE NOW", "Packaged Software", "Packaged Software", "FRED:B985RC1Q027SBEA FRED:PCU518210518210")
_n("cyber", "tech", "Cibersegurança", "Cybersecurity", "cybersecurity;cyber.?attack*;ransomware;data breach;hacker*;vulnerabilit*;zero.day;malware;ciberseguranca;ataque cibernetico;palo alto networks;crowdstrike;fortinet;cisa", "", "PANW CRWD FTNT ZS OKTA", "", "", "FRED:B985RC1Q027SBEA")
_n("hardware", "tech", "Hardware", "Hardware", "smartphone*;iphone;pc shipments;server*;laptop*;storage device*;apple inc;dell;hewlett packard;lenovo;consumer electronics;positivo;optical network*;quantum comput*", "POSI3 INTB3 MLAS3", "AAPL DELL HPE ANET", "Computer Processing Hardware;Telecommunications Equipment",
   "Computer Processing Hardware;Computer Peripherals;Telecommunications Equipment", "FRED:IPG3341S FRED:A34SNO")
_n("it_services", "tech", "Serviços de TI", "IT Services", "it services;consulting firm*;outsourc*;accenture;cognizant;infosys;servicos de ti;ibm", "CSUD3", "IBM ACN CTSH EPAM", "", "Information Technology Services", "FRED:CES6054150001 FRED:PCU518210518210")
# ---- utilities
_n("util", "eq", "Utilidades", "Utilities", "utility company;utilities;setor eletrico", aliases="UTILITIES UTILIDADES", series="FRED:IPUTIL", links="ALT ONS;BNEF GRID")
_n("electric", "util", "Energia elétrica", "Electric Utilities", "electric utilit*;electricity;power plant*;power price*;electric rate*;ratepayer*;energia eletrica;eletricidade;aneel;ccee;pld;distribuidora de energia;geradora*;transmissora*;leilao de energia;leilao de transmissao;reserva de capacidade;tarifa de energia;bandeira tarifaria;eletrobras;axia;cemig;copel;cpfl;equatorial;energisa;engie;eneva;duke energy;nextera;firstenergy;constellation energy",
   "AXIA3 CMIG4 CPFE3 EQTL3 ENGI11 EGIE3 ENEV3 CPLE3 TAEE11 ISAE4 AURE3", "NEE DUK SO AEP D XEL", "Electric Utilities;Alternative Power Generation", "Electric Utilities",
   "SGS:1406 FRED:APU000072610 FRED:IPG2211S FRED:CUSR0000SEHF01 IPEA:ONS12_HIDR12 IPEA:ONS12_EOL12 IPEA:ONS12_SOL12", r"electricity|energia el[eé]trica|bandeira", "POWER ELETRICO ELETRICAS")
_n("grid", "util", "Rede e armazenamento", "Grid & Storage", "grid;transmission line*;interconnection queue;power grid;pjm;miso;ercot;caiso;iso-ne;nyiso;spp;ferc;nerc;capacity market;demand response;virtual power plant*;curtailment;ons;sistema interligado;linha de transmissao;subestac*;rede eletrica;load growth;large load*",
   "TAEE11 ISAE4 ALUP11", "PWR ETN GEV HUBB", "", "", "SGS:1406 FRED:IPG2211S IPEA:ONS12_HIDR12", aliases="GRID REDE")
_n("water", "util", "Saneamento", "Water", "water utilit*;wastewater;drinking water;saneamento;sabesp;copasa;sanepar;agua e esgoto;marco do saneamento", "SBSP3 CSMG3 SAPR11", "AWK WTRG", "Water Utilities", "Water Utilities")
_n("gas_util", "util", "Distribuição de gás", "Gas Utilities", "gas utilit*;gas distribut*;gas encanado;comgas;compass gas;distribuidora de gas;sempra;atmos", "PASS3 CGAS5", "SRE ATO NI", "Gas Distributors", "Gas Distributors", "FRED:CUSR0000SEHF02 YF:NG=F")
# ---- credit
_n("credit", None, "Crédito", "Credit", "credit spread*;corporate bond*;bond issuance;credit market*;default rate*;mercado de credito;spread de credito;covenant*;private credit", aliases="CREDITO", series="FRED:BAMLC0A0CM FRED:BAMLH0A0HYM2 FRED:DRTSCILM", events=r"loan officer|credit", links="CRED;DEB")
_n("credit_hy", "credit", "High yield", "High Yield", "high.yield;junk bond*;speculative grade;leveraged finance;distressed", "", "", "", "", "FRED:BAMLH0A0HYM2 FRED:BAMLH0A1HYBB FRED:BAMLH0A3HYC FRED:BAMLH0A0HYM2EY FRED:BAMLHE00EHYIOAS", aliases="HY")
_n("credit_ig", "credit", "Grau de investimento", "Investment Grade", "investment.grade;corporate bond*;bbb.rated", "", "", "", "", "FRED:BAMLC0A0CM FRED:BAMLC0A4CBBB FRED:AAA10Y FRED:BAA10Y", aliases="IG")
_n("credit_em", "credit", "Mercados emergentes", "Emerging Markets", "emerging market debt;sovereign default;eurobond*;debt restructuring;sovereign bond*;em debt", "", "", "", "", "FRED:BAMLEMCBPIOAS")
_n("credit_loans", "credit", "Empréstimos e crédito privado", "Loans & Private Credit", "leveraged loan*;private credit;direct lending;clo;clos;bdc;bdcs;business development compan*;syndicated loan*", "", "ARCC MAIN OBDC", "", "", "FRED:TOTCI FRED:DRTSCILM FRED:BAMLH0A3HYC", aliases="PRIVATECREDIT")
_n("credit_sec", "credit", "Securitização", "Securitised", "securiti*;cmbs;rmbs;abs issuance;asset.backed;mortgage.backed;covered bond*;fidc*;cri;cra;agency mbs", "", "", "", "", "FRED:MORTGAGE30US FRED:DRSFRMACBS FRED:DRCRELEXFACBS")
_n("credit_br", "credit", "Debêntures (Brasil)", "Brazil Debentures", "debenture*;anbima;credito privado;incentivada*;nota comercial;recuperacao judicial;mercado de capitais", "", "", "", "", "SGS:21086 SGS:20786 SGS:20539", aliases="DEBENTURES", links="DEB")
# ---- economics
_n("econ", None, "BE Economia", "BE Economics", "inflation;gdp;monetary policy;central bank*;interest rate*;economic outlook;recession;inflacao;pib;politica monetaria;banco central;productivity;labor market;labour market",
   aliases="ECONOMICS ECONOMIA MACRO", series="OECD:CLI.G20.M.LI.IX._Z.AA.IX._Z.H FRED:USEPUINDXD", events=r".", links="ECON;CAL;FRD")
_n("econ_us", "econ", "Estados Unidos", "United States", "federal reserve;fomc;u.s. economy;us economy;american economy;payrolls;jobless claims;beige book;treasury yield*;u.s. inflation;fed chair", "", "", "", "",
   "FRED:PAYEMS FRED:UNRATE FRED:CPIAUCSL FRED:PCEPILFE FRED:GDPC1 FRED:ICSA FRED:JTSJOL FRED:FEDFUNDS FRED:INDPRO FRED:RSAFS FRED:USEPUINDXD", aliases="USA EUA", links="MACRO;FRD")
_n("econ_br", "econ", "Brasil", "Brazil", "brazil*;brasil*;copom;selic;ipca;real brasileiro;banco central do brasil;ibge;pnad;pib do brasil;ibc-br", "", "", "", "",
   "SGS:24364 SGS:433 SGS:13522 SGS:432 SGS:24369 SGS:28503 SGS:28473 SGS:22707 SGS:23079 SGS:28763 OECD:CLI.BRA.M.LI.IX._Z.AA.IX._Z.H", aliases="BRASIL BRAZIL", links="MACRO;FOCUS;ECON BRA")
_n("econ_ea", "econ", "Zona do euro", "Euro Area", "euro area;eurozone;ecb;european central bank;euro zone;european union;eu economy;germany;france;italy;spain;zona do euro", "", "", "", "",
   "ESTAT:UNE_RT_M.M.SA.TOTAL.PC_ACT.T.EA21 ESTAT:STS_INPR_M.M.PRD.B-D.SCA.I21.EA20 BIS:WS_CBPOL.D.XM DBN:ECB.SPF.Q.U2.HICP.POINT.LT.Q.AVG DBN:ECB.BLS.Q.U2.ALL.O.E.Z.B3.ST.S.WFNET", aliases="EUROPE EUROPA EURO")
_n("econ_uk", "econ", "Reino Unido", "United Kingdom", "bank of england;uk economy;united kingdom;uk inflation;gilt*;sterling;british", "", "", "", "", "BIS:WS_CBPOL.D.GB OECD:CLI.GBR.M.LI.IX._Z.AA.IX._Z.H", aliases="UK")
_n("econ_jp", "econ", "Japão", "Japan", "bank of japan;japan*;yen;jgb*;boj", "", "", "", "", "BIS:WS_CBPOL.D.JP OECD:CLI.JPN.M.LI.IX._Z.AA.IX._Z.H", aliases="JAPAN")
_n("econ_cn", "econ", "China", "China", "china;chinese;pboc;beijing;yuan;renminbi", "", "", "", "", "BIS:WS_CBPOL.D.CN OECD:CLI.CHN.M.LI.IX._Z.AA.IX._Z.H FRED:PIORECRUSDM", aliases="CHINA")
_n("econ_latam", "econ", "América Latina", "Latin America", "latin america*;mexico;argentina;colombia;chile;peru;america latina;mercosul;mercosur", "", "", "", "", "BIS:WS_CBPOL.D.MX OECD:CLI.MEX.M.LI.IX._Z.AA.IX._Z.H OECD:CLI.BRA.M.LI.IX._Z.AA.IX._Z.H BIS:WS_CBPOL.D.BR", aliases="LATAM")
_n("econ_inf", "econ", "Inflação", "Inflation", "inflation*;consumer price*;cpi;pce price;producer price*;ipca;igp-m;inflacao;price stability;disinflation", "", "", "", "", "FRED:CPIAUCSL FRED:PCEPILFE SGS:433 SGS:13522 SGS:189 FRED:MICH FRED:EXPINF1YR FRED:T5YIFR", r"cpi|pce|ppi|ipca|igp|inflation", "INFLATION INFLACAO", "INFL")
_n("econ_labour", "econ", "Emprego", "Labour", "employment;unemployment;wage*;labor market;labour market;job openings;payroll*;emprego;desemprego;salario*;mercado de trabalho;vacanc*", "", "", "", "", "FRED:PAYEMS FRED:UNRATE FRED:JTSJOL FRED:ICSA SGS:24369 SGS:28763 ESTAT:UNE_RT_M.M.SA.TOTAL.PC_ACT.T.EA21",
   r"payroll|unemployment|jobless|jolts|pnad|caged|emprego|employment", "LABOUR LABOR EMPREGO")
_n("econ_trade", "econ", "Comércio exterior", "Trade", "tariff*;trade war;trade balance;exports;imports;wto;trade deficit;section 301;section 232;tarifaco;tarifas de importacao;comercio exterior;balanca comercial;exportac*;importac*;global trade;omc", "", "", "", "", "SGS:22707 SGS:23079 FRED:DTWEXBGS", r"trade balance|balan[cç]a|exports|imports|current account", "TRADE COMERCIO", "ALT COMEX")
_n("econ_fiscal", "econ", "Fiscal", "Fiscal", "fiscal;budget deficit;public debt;government debt;debt ceiling;treasury auction*;arcabouco fiscal;divida publica;orcamento;arrecadac*;tesouro nacional;deficit;superavit;ajuste fiscal;cbo", "", "", "", "", "SGS:13762 SGS:4513 SGS:5793 FRED:MTSDS133FMS FRED:GFDEBTN", r"budget|fiscal|treasury (statement|budget)|prim[aá]rio|arrecada|d[ií]vida", "FISCAL")
# ---- equity strategy
_n("eqs", None, "BI Estratégia de ações", "BI Equity Strategy", "stock market*;equities;s&p 500;earnings season;valuation*;ibovespa;bolsa de valores;portfolio*", aliases="STRATEGY ESTRATEGIA", series="YF:^GSPC YF:^BVSP FRED:VIXCLS", links="WEI;GICS;SETOR")
_n("eqs_earnings", "eqs", "Lucros", "Earnings", "earnings;profit margin*;earnings season;guidance;cfo;lucro liquido;resultados trimestrais;balanco*", "", "", "", "", "FRED:CP", aliases="EARNINGS", links="EEG;ERN")
_n("eqs_valuation", "eqs", "Valuation", "Valuation", "valuation*;equity risk premium;price.to.earnings;multiple*;cost of capital;bubble;intrinsic value;bolha", "", "", "", "", "FRED:DFII10 FRED:DGS10 FRED:CP", links="EEG;WACC;DCF")
_n("eqs_factors", "eqs", "Fatores e quant", "Factors & Quant", "factor investing;momentum;value premium;quant*;asset pricing;cross.section*;backtest*;low volatility;smart beta;machine learning;portfolio optimi*;volatility model*;option pricing", "", "", "", "", "FRED:VIXCLS", aliases="FACTORS FATORES", links="NEFIN;FCTR;BENCH")
_n("eqs_flows", "eqs", "Fluxos e posição", "Flows & Positioning", "fund flows;etf flows;positioning;buyback*;13f;short interest;recompra;fluxo estrangeiro;leveraged etf*", "", "", "", "", "CFTC:13874A.NET_LEV", aliases="FLOWS FLUXOS", links="FLOW;SI")
_n("eqs_vol", "eqs", "Volatilidade", "Volatility", "volatility;vix;options market;hedging;tail risk;volatilidade;skew", "", "", "", "", "FRED:VIXCLS", aliases="VOLATILITY", links="HIVG;VOLS")
# ---- FICC
_n("ficc", None, "BI Estratégia FICC", "BI FICC Strategy", "fixed income;currencies;commodit*;renda fixa", aliases="FICC", series="FRED:DGS10 FRED:DTWEXBGS FRED:T10Y2Y", links="CURVE;YIELDS")
_n("ficc_rates", "ficc", "Juros", "Rates", "treasury yield*;yield curve;interest rate*;bond market*;duration;term premium;curva de juros;juros futuros;di futuro;ntn-b;breakeven*;gilt*;bund*", "", "", "", "", "FRED:DGS2 FRED:DGS10 FRED:DGS30 FRED:T10Y2Y FRED:DFII10 FRED:T10YIE FRED:T5YIFR", r"auction|fomc|copom|rate decision|leil[aã]o", "RATES JUROS", "CURVE;TERMP;WIRP")
_n("ficc_fx", "ficc", "Câmbio", "FX", "exchange rate*;foreign exchange;u.s. dollar;dollar index;currency;currencies;carry trade;cambio;dolar;taxa de cambio;yen;euro exchange", "", "", "", "", "FRED:DTWEXBGS FRED:DEXBZUS CFTC:102741.NET_NONCOMM", aliases="CAMBIO", links="FXFC;FXIP;USD")
_n("ficc_commodities", "ficc", "Commodities", "Commodities", "commodit*;oil price*;gold;metals;grain*;futures market*;materias.primas", "", "", "", "", "YF:CL=F YF:NG=F YF:HG=F YF:GC=F YF:ZS=F CFTC:067651.NET_MM CFTC:088691.NET_MM CFTC:005602.NET_MM", aliases="COMMODITIES", links="GLCO;COMM;COT")
_n("ficc_funding", "ficc", "Liquidez e funding", "Funding & Liquidity", "repo market;money market fund*;sofr;bank reserves;liquidity;central clearing;discount window;reverse repo;quantitative tightening;funding market*", "", "", "", "", "FRED:SOFR FRED:RRPONTSYD FRED:WALCL FRED:WRESBAL FRED:WTREGEN FRED:STLFSI4", aliases="FUNDING LIQUIDITY")
# ---- ESG
_n("esg", None, "ESG", "ESG", "esg;sustainab*;sustentab*;responsible invest*;green bond*;stewardship", aliases="SUSTAINABILITY", series="WB:EG.ELC.RNEW.ZS.BRA YF:KRBN")
_n("esg_governance", "esg", "Governança", "Governance", "corporate governance;shareholder*;board of directors;proxy*;executive compensation;activist*;say on pay;governanca corporativa;acionista*;conselho de administracao;delaware", aliases="GOVERNANCE GOVERNANCA")
_n("esg_climate", "esg", "Clima", "Climate", "climate;emission*;carbon;net.zero;biodiversity;clima;emissoes;desmatamento;deforestation", series="YF:KRBN WB:EG.ELC.RNEW.ZS.BRA")
_n("esg_reg", "esg", "Regulação ESG", "ESG Regulation", "csrd;issb;sustainability report*;climate disclosure;taxonom*;sfdr;greenwash*;disclosure rule*")
# ---- government and litigation
_n("gov", None, "Governo e litígio", "Government & Litigation", "congress;legislation;government;lawsuit*;court;governo;congresso;projeto de lei", aliases="GOVERNMENT LITIGATION GOVERNO")
_n("gov_antitrust", "gov", "Antitruste", "Antitrust", "antitrust;merger*;monopol*;competition authority;ftc;cade;concentration;cartel;fusao;concorrencia;divestiture;abuse of dominance", aliases="ANTITRUST CADE", links="MNA")
_n("gov_finreg", "gov", "Regulação financeira", "Financial Regulation", "sec;cftc;fdic;occ;financial regulat*;bank regulat*;securities law*;rulemaking;disclosure;cvm;resolucao;basel;esma;crypto regulation;capital rule*;regulacao financeira", aliases="FINREG SEC CVM")
_n("gov_trade", "gov", "Comércio e sanções", "Trade & Sanctions", "tariff*;sanction*;export control*;section 301;section 232;anti.?dumping;usitc;ustr;wto;customs;tarifaco;tarifas de importacao;antidumping;camex", aliases="TARIFFS SANCTIONS")
_n("gov_tax", "gov", "Tributação", "Tax", "tax;taxes;taxation;tax credit*;irs;digital services tax;tributo*;reforma tributaria;imposto*;receita federal;iof;irpf", aliases="TAX IMPOSTOS")
_n("gov_health", "gov", "Política de saúde", "Health Policy", "fda;cms;medicare;medicaid;drug pricing;anvisa;ans;nhs;ema;health policy;affordable care act", aliases="HEALTHPOLICY")
_n("gov_lit", "gov", "Litígio", "Litigation", "lawsuit*;litigation;settlement*;fraud;indict*;convict*;class action;enforcement action*;insider trading;ponzi;plea*;penalt*;acao judicial;processo judicial", aliases="LAWSUITS LITIGIO")

ROOTS = [n for n, v in NODES.items() if v["parent"] is None]
CHILDREN: dict[str, list[str]] = {}
for _k, _v in NODES.items():
    if _v["parent"]:
        CHILDREN.setdefault(_v["parent"], []).append(_k)
# Energy-transition nodes: what BNEF lists (group=bnef adds the items of the feeds flagged "bnef").
BNEF_NODES = ["renew", "bio", "solar", "wind", "storage", "hydrogen", "nuclear", "carbon", "ev", "grid"]


def subtree(nid: str) -> list[str]:
    out, stack = [], [nid]
    while stack:
        x = stack.pop(0)
        out.append(x)
        stack += CHILDREN.get(x, [])
    return out


def path(nid: str) -> list[str]:
    out = []
    while nid:
        out.insert(0, nid)
        nid = NODES[nid]["parent"]
    return out


def root_of(nid: str) -> str:
    return path(nid)[0]


def series_of(nid: str, limit: int = 60) -> list[str]:
    """Own series of a node, then its descendants' (each once)."""
    seen: dict[str, None] = {}
    for x in subtree(nid):
        for s in NODES[x]["series"]:
            seen.setdefault(s)
    return list(seen)[:limit]


def headline_series(nid: str, limit: int = 12) -> list[str]:
    """Series of a node's key data: its own first, then one at a time from each descendant in turn."""
    lists = [list(NODES[x]["series"]) for x in subtree(nid)]
    out = list(dict.fromkeys(lists[0]))
    i = 0
    while len(out) < limit and any(len(x) > i for x in lists[1:]):
        for x in lists[1:]:
            if len(x) > i and x[i] not in out and len(out) < limit:
                out.append(x[i])
        i += 1
    return out[:limit]


# The node whose library shows each series first (Key Data rows carry it).
SERIES_NODE: dict[str, str] = {}
for _k in NODES:
    for _s in NODES[_k]["series"]:
        # a leaf is more specific than its parent
        if _s not in SERIES_NODE or len(path(_k)) > len(path(SERIES_NODE[_s])):
            SERIES_NODE.setdefault(_s, _k)
# BI home key data: a fixed cross-section of the library (one or two per area), refreshed in the background.
HOME_SERIES = ["YF:BZ=F", "YF:TTF=F", "YF:TIO=F", "YF:ZS=F", "SGS:21082", "SGS:20714", "FRED:BAMLH0A0HYM2", "FRED:DGS10", "FRED:MORTGAGE30US", "SGS:24364", "SGS:13522", "SGS:24369",
               "FRED:PAYEMS", "FRED:CPIAUCSL", "FRED:ICSA", "FRED:RSAFS", "FRED:HOUST", "FRED:TOTALSA", "FRED:IPG3344S", "FRED:DGORDER", "IPEA:ANP12_PDPET12", "IPEA:ONS12_SOL12",
               "IPEA:IBSIE12_QSCAB12", "IPEA:ABATE12_ABPEBV12", "SGS:1378", "SGS:1406", "FRED:CPIMEDSL", "FRED:NFCI", "YF:ICLN", "YF:LIT"]

# ---- themes (cross-sector): id, pt, en, dictionary, chart series
THEMES: list[dict] = [
    {"id": t[0], "pt": t[1], "en": t[2], "words": [w.strip() for w in t[3].split(";")], "series": t[4].split(), "bnef": t[5] if len(t) > 5 else False}
    for t in (
        ("ai", "IA e data centers", "AI & data centres", "artificial intelligence;ai boom;ai model*;generative ai;data center*;data centre*;hyperscaler*;gpu;gpus;inteligencia artificial;openai;anthropic;nvidia", "YF:SMH FRED:IPG3344S", False),
        ("tariffs", "Tarifas e cadeias", "Tariffs & supply chains", "tariff*;trade war;section 301;section 232;export control*;supply chain*;tarifaco;tarifas de importacao;tarifas dos eua;reshoring;anti.?dumping;decoupling", "FRED:DTWEXBGS SGS:22707", False),
        ("transition", "Transição energética", "Energy transition", "energy transition;renewable*;clean energy;net.zero;solar;wind power;offshore wind;transicao energetica;renovave*;decarboni*;descarboniza*", "YF:ICLN YF:TAN", True),
        ("private_credit", "Crédito privado", "Private credit", "private credit;direct lending;leveraged loan*;clo;clos;bdc;bdcs;business development compan*;private debt", "FRED:BAMLH0A3HYC FRED:TOTCI", False),
        ("higher", "Juros altos por mais tempo", "Higher for longer", "higher for longer;term premium;rate cut*;interest rate hike*;interest rate increase*;yield curve;selic;copom;fomc;monetary tightening;restrictive monetary", "FRED:DGS10 SGS:432", False),
        ("br_fiscal", "Fiscal no Brasil", "Brazil fiscal", "arcabouco fiscal;ajuste fiscal;divida publica;resultado primario;orcamento;arrecadac*;tesouro nacional;precatorio*;reforma tributaria;brazil* fiscal", "SGS:13762 SGS:5793", False),
        ("el_nino", "El Niño e alimentos", "El Niño & food", "el nino;la nina;drought*;food price*;crop failure*;seca;estiagem;quebra de safra;preco dos alimentos;heatwave*", "YF:ZS=F YF:KC=F", False),
        ("glp1", "Obesidade / GLP-1", "Obesity / GLP-1", "glp-1;obesity;wegovy;ozempic;zepbound;mounjaro;semaglutide;tirzepatide;obesidade;canetas emagrecedoras", "FRED:PCU325412325412", False),
        ("reshoring", "Reindustrialização", "Reshoring", "reshoring;nearshoring;industrial policy;chips act;new factory;manufacturing investment;politica industrial;nova industria brasil", "FRED:IPMAN FRED:TTLCONS", False),
        ("payments", "Pagamentos digitais", "Digital payments", "stablecoin*;digital currency;cbdc;digital euro;pix;drex;tokeni*;instant payment*;open finance;digital wallet*", "SGS:21129", False),
        ("cre", "Imóveis comerciais", "Commercial real estate", "commercial real estate;office vacanc*;cmbs;office building*;multifamily;lajes corporativas;warehouse demand", "FRED:COMREPUSQ159N FRED:DRCRELEXFACBS", False),
        ("defence", "Defesa", "Defence", "defense spending;defence spending;military spending;rearmament;nato;missile defense;gastos com defesa;defense contract*", "FRED:ADEFNO", False),
        ("grid_storage", "Rede e armazenamento", "Grid & storage", "power grid;transmission line*;interconnection;energy storage;battery storage;bess;large load*;curtailment;armazenamento;leilao de transmissao;sistema interligado;capacity market", "SGS:1406 YF:LIT", True),
        ("solar", "Solar", "Solar", "solar;photovoltaic*;fotovoltaic*;energia solar;pv module*;perovskite", "IPEA:ONS12_SOL12 YF:TAN", True),
        ("wind", "Eólica", "Wind", "wind farm*;wind power;offshore wind;onshore wind;wind turbine*;eolica*;eolico*;parque eolico", "IPEA:ONS12_EOL12 YF:ICLN", True),
        ("evs", "Veículos elétricos e baterias", "EVs & batteries", "electric vehicle*;electric car*;ev;evs;ev sales;battery pack*;lithium;charging station*;charging network;carro eletrico;veiculos eletricos;gigafactory", "YF:LIT FRED:TOTALSA", True),
        ("hydrogen", "Hidrogênio", "Hydrogen", "hydrogen;electroly*;fuel cell*;hidrogenio;green ammonia", "YF:ICLN", True),
        ("carbon", "Carbono e finanças climáticas", "Carbon & climate finance", "carbon market*;carbon credit*;carbon pric*;emissions trading;climate finance;mercado de carbono;credito* de carbono;cbam;cop31", "YF:KRBN", True),
        ("oil_transition", "Transição de óleo e gás", "Oil & gas transition", "carbon capture;ccs;ccus;methane emission*;oil major*;oil demand;peak oil;refinery closure*;lng;demanda por petroleo", "YF:BZ=F YF:TTF=F", True),
        ("biofuels", "Biocombustíveis e SAF", "Biofuels & SAF", "biofuel*;ethanol;biodiesel;renewable diesel;sustainable aviation fuel;saf;biogas;biomethane;biometano;biocombustive*;etanol", "YF:SB=F YF:ZC=F", True),
        ("dc_demand", "Demanda de data centers", "Data-centre power demand", "data center power;data center*;data centers;hyperscaler*;large load*;load growth;power demand;ai power", "FRED:IPG2211S", True),
        ("nuclear", "Nuclear", "Nuclear", "nuclear;reactor*;uranium;small modular reactor*;smr;uranio;angra 3", "YF:URA", True),
    )]
THEME_BY_ID = {t["id"]: t for t in THEMES}

# ---- spotlight charts: node -> {pt, en, ids, kind, years, mode}
SPOTLIGHTS: dict[str, dict] = {
    "banks": {"pt": "Inadimplência do crédito por segmento (Brasil)", "en": "Brazil credit delinquency by segment", "ids": ["SGS:21082", "SGS:21112", "SGS:21086", "SGS:21129"], "kind": "line"},
    "consumer_fin": {"pt": "Inadimplência nos bancos dos EUA", "en": "US bank delinquency rates", "ids": ["FRED:DRCCLACBS", "FRED:DRSFRMACBS", "FRED:DRCRELEXFACBS"], "kind": "line"},
    "ref": {"pt": "Margem de refino 3-2-1", "en": "3-2-1 refining margin", "ids": ["CRACK:321"], "kind": "line", "years": 2},
    "cong": {"pt": "Brent e WTI", "en": "Brent and WTI", "ids": ["FRED:DCOILBRENTEU", "FRED:DCOILWTICO"], "kind": "line", "years": 2},
    "lng": {"pt": "Gás natural: Ásia, Europa e EUA", "en": "Natural gas: Asia, Europe and US", "ids": ["FRED:PNGASJPUSDM", "FRED:PNGASEUUSDM"], "kind": "line"},
    "electric": {"pt": "Geração elétrica do SIN por fonte", "en": "Brazil power generation by source", "ids": ["IPEA:ONS12_HIDR12", "IPEA:ONS12_EOL12", "IPEA:ONS12_SOL12"], "kind": "stacked", "years": 3},
    "renew": {"pt": "Geração eólica e solar no Brasil", "en": "Brazil wind and solar generation", "ids": ["IPEA:ONS12_EOL12", "IPEA:ONS12_SOL12"], "kind": "stacked", "years": 5},
    "re": {"pt": "Preços de casas e hipoteca (EUA, base 100)", "en": "US home prices vs mortgage rate (base 100)", "ids": ["FRED:CSUSHPINSA", "FRED:MORTGAGE30US"], "kind": "line", "mode": "index"},
    "homebuilders": {"pt": "Casas iniciadas e licenças (EUA)", "en": "US housing starts and permits", "ids": ["FRED:HOUST", "FRED:PERMIT"], "kind": "line"},
    "protein": {"pt": "Abate no Brasil: bovinos e frangos", "en": "Brazil slaughter: cattle and chicken", "ids": ["IPEA:ABATE12_ABPEBV12", "IPEA:ABATE12_ABPEFR12"], "kind": "bar", "years": 3},
    "semis": {"pt": "Semicondutores: produção e preços (base 100)", "en": "Semiconductors: output and prices (base 100)", "ids": ["FRED:IPG3344S", "FRED:PCU334413334413"], "kind": "line", "mode": "index"},
    "autos": {"pt": "Veículos no Brasil: produção e vendas", "en": "Brazil vehicles: output and sales", "ids": ["SGS:1373", "SGS:1378"], "kind": "bar", "years": 3},
    "steel": {"pt": "Minério de ferro e cobre (base 100)", "en": "Iron ore and copper (base 100)", "ids": ["FRED:PIORECRUSDM", "FRED:PCOPPUSDM"], "kind": "line", "mode": "index"},
    "agri": {"pt": "Soja, milho e trigo (preços FMI)", "en": "Soybeans, corn and wheat (IMF prices)", "ids": ["FRED:PSOYBUSDM", "FRED:PMAIZMTUSDM", "FRED:PWHEAMTUSDM"], "kind": "line"},
    "credit": {"pt": "Spreads de crédito corporativo", "en": "Corporate credit spreads", "ids": ["FRED:BAMLH0A0HYM2", "FRED:BAMLC0A0CM", "FRED:BAMLEMCBPIOAS"], "kind": "line", "years": 3},
    "econ_br": {"pt": "Selic e IPCA em 12 meses", "en": "Selic and 12-month IPCA", "ids": ["SGS:432", "SGS:13522"], "kind": "line"},
    "econ_us": {"pt": "Desemprego e fed funds (EUA)", "en": "US unemployment and fed funds", "ids": ["FRED:UNRATE", "FRED:FEDFUNDS"], "kind": "line"},
    "ficc_rates": {"pt": "Treasuries de 2, 10 e 30 anos", "en": "2-, 10- and 30-year Treasuries", "ids": ["FRED:DGS2", "FRED:DGS10", "FRED:DGS30"], "kind": "line", "years": 3},
    "eqs": {"pt": "S&P 500 e Ibovespa (base 100)", "en": "S&P 500 and Ibovespa (base 100)", "ids": ["YF:^GSPC", "YF:^BVSP"], "kind": "line", "mode": "index", "years": 3},
    "trucking": {"pt": "Frete: Cass e tonelagem (base 100)", "en": "Freight: Cass and truck tonnage (base 100)", "ids": ["FRED:FRGSHPUSM649NCIS", "FRED:TRUCKD11"], "kind": "line", "mode": "index"},
    "hc": {"pt": "Inflação médica (EUA, base 100)", "en": "US medical inflation (base 100)", "ids": ["FRED:CPIMEDSL", "FRED:PCU325412325412", "FRED:CUSR0000SEMD"], "kind": "line", "mode": "index"},
    "tech": {"pt": "Investimento em software e P&D (EUA)", "en": "US software and R&D investment", "ids": ["FRED:B985RC1Q027SBEA", "FRED:Y694RC1Q027SBEA"], "kind": "bar"},
}

# ---- surveys page: (group pt, group en, [series ids], note)
SURVEYS = [
    ("Focus (BCB)", "Focus (BCB)", [], "focus"),
    ("SLOOS (Fed): crédito nos EUA", "SLOOS (Fed): US lending", ["FRED:DRTSCILM", "FRED:DRTSCLCC"], ""),
    ("Bank Lending Survey e SPF (BCE)", "Bank Lending Survey and SPF (ECB)", ["DBN:ECB.BLS.Q.U2.ALL.O.E.Z.B3.ST.S.WFNET", "DBN:ECB.SPF.Q.U2.HICP.POINT.LT.Q.AVG"], ""),
    ("Famílias (EUA)", "Households (US)", ["FRED:UMCSENT", "FRED:MICH", "FRED:EXPINF1YR"], ""),
    ("Brasil: indústria, construção e consumo", "Brazil: industry, construction and consumers", ["IPEA:CNI12_NUCAP12", "IPEA:CE12_CUTIND12", "IPEA:FGV12_ICSTCA12", "SGS:4393"], ""),
    ("Indicadores antecedentes (OCDE)", "Leading indicators (OECD)", ["OECD:CLI.G20.M.LI.IX._Z.AA.IX._Z.H", "OECD:CLI.BRA.M.LI.IX._Z.AA.IX._Z.H", "OECD:CLI.CHN.M.LI.IX._Z.AA.IX._Z.H"], ""),
]

# region words for items: region -> accent-folded phrases
REGION_WORDS = {
    "BR": "brazil*;brasil*;sao paulo;rio de janeiro;petrobras;b3;ibovespa;selic;copom;bcb",
    "LATAM": "latin america*;america latina;mexic*;argentin*;chile*;colombia*;peru*;mercosul;mercosur",
    "NA": "united states;u.s.;us economy;american;federal reserve;canad*;washington;california;texas;new york;estados unidos;eua",
    "EMEA": "europe*;euro area;eurozone;germany;german;france;french;italy;spain;united kingdom;uk;britain;british;poland;sweden;norway;netherlands;russia*;ukrain*;turkey;saudi*;uae;africa*;nigeria*;egypt*;middle east;ireland;switzerland;swiss;europa",
    "APAC": "china;chinese;japan*;india;indian;korea*;taiwan*;australia*;singapore;indonesia*;vietnam*;thailand;malaysia;asia*;hong kong",
}

_RX_CACHE: dict[str, re.Pattern] = {}


def words_rx(words) -> re.Pattern | None:
    """One alternation with word boundaries over accent-folded phrases; '*' at the end = any ending; '.?' kept, '.' = any
    separator ('net.zero' matches 'net zero' and 'net-zero')."""
    words = words if isinstance(words, list) else [w.strip() for w in words.split(";") if w.strip()]
    if not words:
        return None
    key = "|".join(words)
    if key not in _RX_CACHE:
        parts = []
        for w in words:
            star = w.endswith("*")
            w = fold(w.rstrip("*"))
            body = re.escape(w).replace(r"\.\?", "[ -]?").replace(r"\*", r"\w*")
            if re.search(r"[a-z]\\\.[a-z]{2}", body):  # 'net.zero', 'high.yield' (not 'u.s.')
                body = body.replace(r"\.", "[ -]")
            body = body.replace(r"\ ", r"\s+")
            parts.append(body + (r"\w*" if star else ""))
        parts.sort(key=len, reverse=True)
        _RX_CACHE[key] = re.compile(r"(?<![a-z0-9])(?:" + "|".join(parts) + r")(?![a-z0-9])")
    return _RX_CACHE[key]


def node_rx(nid: str) -> re.Pattern | None:
    return words_rx(NODES[nid]["words"])


def label(nid: str, lang: str = "pt") -> str:
    return NODES[nid]["en" if lang == "en" else "pt"]
