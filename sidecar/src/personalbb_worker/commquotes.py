"""COMM prices of the products that only the CFTC list names (no curve of their own in commcatalog): which free source quotes
each one, how its reference contract is chosen, and the background job that keeps the ICE quotes.

ICE_PRODUCTS  CFTC contract code -> ICE product: product-guide page id, productId and hubId of the page's own JSON
              (www.ice.com/marketdata/api/productguide/charting/contract-data), price unit, contract size. Matched by hand on
              2026-12-13 against ICE's product list (www.ice.com/api/productguide/info/codes/all/csv); the ids are read from
              each product page (/products/<page id>/data). The CFTC names its contracts its own way, so the ICE name is shown
              as the contract.
YAHOO_PRODUCTS CFTC code -> Yahoo root of NYMEX / COMEX / CME contracts Yahoo lists: its month contracts (daily settlement,
              also on days without a trade) and the continuous "=F" line (last trade).
NO_FREE       why the rest show no price (COMM shows the reason instead of a bare dash): CME Group blocks scripted access to
              its quote pages, Nodal publishes settlements only behind a captcha, MIAX only in a licensed dxFeed widget.

ICE answers HTTP 429 to bursts, so its ~130 products are read by one background thread, one product every GAP seconds,
each kept TTL seconds in kv (commquotes:ice:<productId>:<hubId>). The catalogue serves what is stored and starts the
thread when something is missing or old; a refusal pauses it (Retry-After, else COOL seconds). No thread in fixtures mode.
"""

import threading
import time
from datetime import date, timedelta

from . import config, kvcache
from .net import SourceError
from .sources import icefut, yahoofut

TTL = 30 * 60
GAP = 2.5
COOL = 20 * 60
RECENT_DAYS = 4      # an ICE trade older than this gives way to the contract's settlement
FRESH_DAYS = 10      # as commcurve: a price older than this is "stale" (shown with its date)
OLD_DAYS = 45        # thin Yahoo lines: older than this is not shown at all
BACKGROUND = True    # tests turn the thread off
KEY = "commquotes:ice"

# code: (ICE page id, productId, hubId, unit, contract size, ICE product name, prompt: the reference is the next delivery month)
ICE_PRODUCTS: dict[str, tuple] = {
    "0063CC": (65898897, 20113, 23385, 'USD/MWh', '10 MWh representing 10 New Jersey SRECs', 'New Jersey Solar Renewable Energy Certificate Future', False),
    "0063CH": (65898904, 20117, 23389, 'USD/MWh', '100 MWh representing 100 Qualifying Class 1 RECs', 'PJM Tri Qualified Renewable Energy Certificate Class I Future', False),
    "0063CU": (68358300, 20500, 23577, 'USD/t CO2', '100 metric tons (where 1 LCFS Credit is 1 metric ton)', 'Biofuel Outright - California Low Carbon Fuel Standard Credit (OPIS) Future', False),
    "0063CW": (68361253, 20499, 23576, 'USD/RIN', '50,000 RINs', 'Biofuel Outright - D6 RINs (OPIS) Future', False),
    "0063DA": (65898879, 20108, 23380, 'USD/MWh', '10 MWh representing 10 qualifying SRECs', 'Pennsylvania Solar Alternative Energy Credit Future', False),
    "0063DB": (71090475, 22324, 24991, 'USD/allowance (diff.)', '1 California Carbon Allowances futures contract', 'California Carbon Allowance Current Auction Clearing Price', False),
    "0063DG": (69732298, 21781, 24559, 'USD/RIN', '50,000 RINs', 'Biofuel Outright - D4 RINs (OPIS) Future', False),
    "0063DK": (65898880, 20109, 23381, 'USD/MWh', '100 MWh representing 100 Class 1 RECs', 'Connecticut Compliance Renewable Energy Certificate Class I Future', False),
    "0063DL": (65898881, 20110, 23382, 'USD/MWh', '100 MWh representing 100 Class I RECs', 'Massachusetts Compliance Renewable Energy Certificate Class I Future', False),
    "0063DM": (65898876, 20105, 23377, 'USD/MWh', '100 MWh representing 100 Tier 1 RECs', 'Maryland Compliance Renewable Energy Credit Tier 1 Future', False),
    "0063DN": (65898878, 20107, 23379, 'USD/MWh', '10 MWh representing 10 qualifying SRECs', 'Maryland Solar Renewable Energy Credit Future', False),
    "0063DQ": (65898930, 20111, 23383, 'USD/MWh', '100 MWh representing 100 Class I RECs', 'NEPOOL Dual Qualified Compliance Renewable Energy Certificate Class I Future', False),
    "0063DR": (65898875, 20104, 23376, 'USD/MWh', '100 MWh representing 100 Class 1 RECs', 'New Jersey Compliance Renewable Energy Certificate Class I Future', False),
    "0063DT": (65898877, 20106, 23378, 'USD/MWh', '100 MWh representing 100 Tier I RECs', 'Pennsylvania Compliance Alternative Energy Credit Tier I Future', False),
    "0063EA": (83045664, 29102, 29812, 'USD/allowance', '1,000 Washington Carbon Allowances', 'Washington Carbon Allowance Vintage 2026 Future', False),
    "0063EE": (82612870, 27756, 28781, 'USD/allowance', '1,000 California Carbon Allowances', 'California Carbon Allowance Vintage 2026 Future', False),
    "0063EI": (83046819, 29813, 30030, 'USD/allowance', '1,000 California Carbon Allowances', 'California Carbon Allowance Vintage 2027 Future', False),
    "0063EM": (83047265, 30061, 30210, 'USD/allowance', '1,000 RGGI CO2 Allowances', 'Regional Greenhouse Gas Initiative Vintage 2026 Future', False),
    "0063F6": (83048585, 31322, 31078, 'USD/allowance', '1,000 RGGI CO2 Allowances', 'Regional Greenhouse Gas Initiative Vintage 2027 Future', False),
    "02141B": (6753543, 1892, 1689, 'USD/bbl', '1,000 barrels', 'Fuel Oil Outright - USGC HSFO (Platts) Future', True),
    "02141C": (6753390, 1891, 1688, 'USD/bbl', '1,000 barrels (157.50 metric tonnes)', 'Fuel Oil Diff - USGC HSFO (Platts) vs Fuel Oil 3.5% FOB Rotterdam Barges (Platts) Future (in bbls)', True),
    "02141R": (6753290, 2925, 3603, 'USD/bbl', '1,000 barrels', 'Fuel Oil Crack - USGC HSFO (Platts) vs Brent 1st Line Future', True),
    "023391": (6590258, 53, 68, 'USD/MMBtu', '2500 MMBtus', 'Henry LD1 Fixed Price Future', True),
    "023392": (6590264, 261, 470, 'USD/MMBtu', '2500 MMBtus', 'Henry Penultimate Fixed Price Future', True),
    "023393": (6590152, 455, 628, 'USD/MMBtu', '2500 MMBtus', 'Socal Border Basis Future', True),
    "023394": (6590150, 454, 627, 'USD/MMBtu', '2500 MMBtus', 'PG&E Citygate Basis Future', True),
    "023395": (6590145, 432, 625, 'USD/MMBtu', '2500 MMBtus', 'NWP Rockies Basis Future', True),
    "023396": (6590123, 451, 620, 'USD/MMBtu', '2500 MMBtus', 'AB NIT Basis Future', True),
    "023397": (6590132, 452, 621, 'USD/MMBtu', '2500 MMBtus', 'Chicago Basis Future', True),
    "023398": (6590137, 431, 623, 'USD/MMBtu', '2500 MMBtus', 'HSC Basis Future', True),
    "023399": (6590171, 439, 634, 'USD/MMBtu', '2500 MMBtus', 'Waha Basis Future', True),
    "02339E": (6590124, 2145, 2366, 'USD/MMBtu', '2500 MMBtus', 'Algonquin Citygates Basis Future', True),
    "02339P": (6590178, 3961, 4795, 'USD/MMBtu', '2500 MMBtus', 'CG-Mainline Index Future', True),
    "02339Q": (6590179, 462, 647, 'USD/MMBtu', '2500 MMBtus', 'Chicago Index Future', True),
    "02339S": (6590180, 3050, 3664, 'USD/MMBtu', '2500 MMBtus', 'CIG Rockies Index Future', True),
    "02339U": (6590129, 442, 637, 'USD/MMBtu', '2500 MMBtus', 'CIG Rockies Basis Future', True),
    "02339W": (6590157, 437, 632, 'USD/MMBtu', '2500 MMBtus', 'TCO Basis Future', True),
    "02339Y": (6590126, 2071, 1941, 'USD/MMBtu', '2500 MMBtus', 'CG-Mainline Basis Future', True),
    "0233A2": (6590181, 1631, 1511, 'USD/MMBtu', '2500 MMBtus', 'Eastern Gas South Index Future', True),
    "0233A3": (6590133, 440, 635, 'USD/MMBtu', '2500 MMBtus', 'Eastern Gas South Basis Future', True),
    "0233A8": (6590153, 436, 631, 'USD/MMBtu', '2500 MMBtus', 'EP San Juan Basis Future', True),
    "0233AG": (6590136, 430, 622, 'USD/MMBtu', '2500 MMBtus', 'Henry Basis Future', True),
    "0233AH": (6590185, 457, 648, 'USD/MMBtu', '2500 MMBtus', 'Henry Index Future', True),
    "0233AM": (6590186, 458, 649, 'USD/MMBtu', '2500 MMBtus', 'HSC Index Future', True),
    "0233AN": (6590188, 3157, 3949, 'USD/MMBtu', '2500 MMBtus', 'Michcon Index Future', True),
    "0233AQ": (6590140, 444, 639, 'USD/MMBtu', '2500 MMBtus', 'Michcon Basis Future', True),
    "0233B1": (6590143, 434, 629, 'USD/MMBtu', '2500 MMBtus', 'NGPL TXOK Basis Future', True),
    "0233BB": (6590144, 448, 643, 'USD/MMBtu', '2500 MMBtus', 'NNG Ventura Basis Future', True),
    "0233BD": (6590194, 2073, 1942, 'USD/MMBtu', '2500 MMBtus', 'NWP Rockies Index Future', True),
    "0233BH": (6590139, 453, 624, 'USD/MMBtu', '2500 MMBtus', 'Malin Basis Future', True),
    "0233BL": (6590148, 435, 630, 'USD/MMBtu', '2500 MMBtus', 'Panhandle Basis Future', True),
    "0233CC": (6590168, 3028, 3647, 'USD/MMBtu', '2500 MMBtus', 'TETCO WLA Basis Future', True),
    "0233CG": (6590207, 1883, 1681, 'USD/MMBtu', '2500 MMBtus', 'TETCO M3 Index Future', True),
    "0233CH": (6590161, 489, 672, 'USD/MMBtu', '2500 MMBtus', 'TETCO M3 Basis Future', True),
    "0233CM": (6590160, 2588, 3025, 'USD/MMBtu', '2500 MMBtus', 'TGT Zone 1 Basis Future', True),
    "0233CS": (6590213, 3056, 3675, 'USD/MMBtu', '2500 MMBtus', 'Transco Station 85 (Zone 4) Index Future', True),
    "0233CU": (6590169, 438, 633, 'USD/MMBtu', '2500 MMBtus', 'Transco Zone 6 (NY) Basis Future', True),
    "0233CV": (6590215, 1907, 1902, 'USD/MMBtu', '2500 MMBtus', 'Transco Zone 6 (NY) Index Future', True),
    "0233CW": (6590165, 1629, 1509, 'USD/MMBtu', '2500 MMBtus', 'Transco Station 85 (Zone 4) Basis Future', True),
    "0233D4": (6590216, 460, 653, 'USD/MMBtu', '2500 MMBtus', 'Waha Index Future', True),
    "0233DC": (6590210, 3037, 3657, 'USD/MMBtu', '2500 MMBtus', 'TGT Zone 1 Index Future', True),
    "0233DR": (37042680, 15566, 17913, 'USD/MMBtu', '2500 MMBtus', 'TETCO M2 Basis Future (Receipts)', True),
    "0233DT": (32749935, 15802, 18103, 'USD/MMBtu', '2500 MMBtus', 'Transco Leidy Basis Future', True),
    "0233DW": (42944096, 15997, 18533, 'USD/MMBtu', '2500 MMBtus', 'TETCO M2 Index Future (Receipts)', True),
    "0233EB": (55408424, 18620, 21494, 'USD/MMBtu', '2500 MMBtus', 'REX Zone 3 Basis Future', True),
    "0233ED": (55408426, 18622, 21496, 'USD/MMBtu', '2500 MMBtus', 'REX Zone 3 Index Future', True),
    "0233FJ": (82270888, 27001, 28335, 'USD/MMBtu', '2500 MMBtus', 'Transco Zone 5 South Basis Future', True),
    "064391": (6590351, 318, 338, 'USD/MWh', '1 MW', 'Mid-Columbia Day-Ahead Peak Fixed Price Future', True),
    "064392": (6590421, 502, 676, 'USD/MWh', '1 MW', 'Mid-Columbia Day-Ahead Off-Peak Fixed Price Future', True),
    "064394": (6590424, 19697, 389, 'USD/MWh', '1 MW', 'PJM Western Hub Real-Time Off-Peak Fixed Price Future', True),
    "064395": (6590382, 288, 340, 'USD/MWh', '1 MW', 'CAISO SP-15 Day-Ahead Peak Fixed Price Future', True),
    "064396": (6590420, 505, 679, 'USD/MWh', '1 MW', 'CAISO SP-15 Day-Ahead Off-Peak Fixed Price Future', True),
    "06439A": (6590389, 19680, 527, 'USD/MWh', '1 MW', 'PJM AEP Dayton Hub Real-Time Off-Peak Fixed Price Future', True),
    "06439B": (6590354, 19679, 526, 'USD/MWh', '1 MW', 'PJM AEP Dayton Hub Real-Time Peak Fixed Price Future', True),
    "06439C": (6590388, 2162, 2397, 'USD/MWh', '1 MW', 'PJM AEP Dayton Hub Day-Ahead Off-Peak Fixed Price Future', True),
    "06439F": (6590327, 2160, 2396, 'USD/MWh', '1 MW', 'PJM AEP Dayton Hub Day-Ahead Peak Fixed Price Future', True),
    "06439K": (6590404, 1861, 1663, 'USD/MWh', '1 MW', 'MISO Indiana Hub Day-Ahead Off-Peak Fixed Price Future', True),
    "06439L": (6590394, 19686, 535, 'USD/MWh', '1 MW', 'MISO Indiana Hub Real-Time Off-Peak Fixed Price Future', True),
    "06439N": (6590336, 19681, 607, 'USD/MWh', '1 MW', 'ERCOT Houston 345KV Real-Time Peak Fixed Price Future', True),
    "06439Q": (6590395, 1862, 1664, 'USD/MWh', '1 MW', 'ERCOT Houston 345KV Real-Time Off-Peak Fixed Price Future', True),
    "06439R": (6590337, 19682, 608, 'USD/MWh', '1 MW', 'ERCOT North 345KV Real-Time Peak Fixed Price Future', True),
    "06439S": (6590338, 19683, 610, 'USD/MWh', '1 MW', 'ERCOT South 345KV Real-Time Peak Fixed Price Future', True),
    "06439U": (6590439, 1864, 1666, 'USD/MWh', '1 MW', 'ERCOT South 345KV Real-Time Off-Peak Fixed Price Future', True),
    "06439V": (6590339, 19684, 611, 'USD/MWh', '1 MW', 'ERCOT West 345KV Real-Time Peak Fixed Price Future', True),
    "06439W": (6590441, 1865, 1667, 'USD/MWh', '1 MW', 'ERCOT West 345KV Real-Time Off-Peak Fixed Price Future', True),
    "0643A7": (6590496, 1869, 1671, 'USD/MWh', '50 MWh', 'ERCOT North 345KV Real-Time Off-Peak Daily Fixed Price Future', True),
    "0643A8": (6590406, 1863, 1665, 'USD/MWh', '1 MW', 'ERCOT North 345KV Real-Time Off-Peak Fixed Price Future', True),
    "0643AZ": (6590349, 1860, 1662, 'USD/MWh', '1 MW', 'MISO Indiana Hub Day-Ahead Peak Fixed Price Future', True),
    "0643B3": (6590331, 19685, 534, 'USD/MWh', '1 MW', 'MISO Indiana Hub Real-Time Peak Fixed Price Future', True),
    "0643BC": (6590409, 2154, 2380, 'USD/MWh', '1 MW', 'PJM NI Hub Day-Ahead Off-Peak Fixed Price Future', True),
    "0643BE": (6590360, 2152, 2379, 'USD/MWh', '1 MW', 'PJM NI Hub Day-Ahead Peak Fixed Price Future', True),
    "0643BF": (6590414, 19688, 406, 'USD/MWh', '1 MW', 'ISO New England Massachusetts Hub Day-Ahead Off-Peak Fixed Price Future', True),
    "0643BG": (6590357, 19687, 405, 'USD/MWh', '1 MW', 'ISO New England Massachusetts Hub Day-Ahead Peak Fixed Price Future', True),
    "0643BM": (6590362, 319, 339, 'USD/MWh', '1 MW', 'CAISO NP-15 Day-Ahead Peak Fixed Price Future', True),
    "0643BR": (6590423, 504, 678, 'USD/MWh', '1 MW', 'CAISO NP-15 Day-Ahead Off-Peak Fixed Price Future', True),
    "0643BS": (6590410, 19690, 493, 'USD/MWh', '1 MW', 'PJM NI Hub Real-Time Off-Peak Fixed Price Future', True),
    "0643BT": (6590371, 19689, 494, 'USD/MWh', '1 MW', 'PJM NI Hub Real-Time Peak Fixed Price Future', True),
    "0643BW": (6590361, 19695, 149, 'USD/MWh', '1 MW', 'NYISO Zone J Day-Ahead Peak Fixed Price Future', True),
    "0643BX": (6590411, 19696, 164, 'USD/MWh', '1 MW', 'NYISO Zone J Day-Ahead Off-Peak Fixed Price Future', True),
    "0643BY": (6590355, 19691, 147, 'USD/MWh', '1 MW', 'NYISO Zone A Day-Ahead Peak Fixed Price Future', True),
    "0643BZ": (6590390, 19692, 162, 'USD/MWh', '1 MW', 'NYISO Zone A Day-Ahead Off-Peak Fixed Price Future', True),
    "0643C3": (6590359, 19693, 148, 'USD/MWh', '1 MW', 'NYISO Zone G Day-Ahead Peak Fixed Price Future', True),
    "0643C4": (6590408, 19694, 163, 'USD/MWh', '1 MW', 'NYISO Zone G Day-Ahead Off-Peak Fixed Price Future', True),
    "0643CB": (6590378, 287, 337, 'USD/MWh', '1 MW', 'Palo Verde Day-Ahead Peak Fixed Price Future', True),
    "0643CC": (6590425, 503, 677, 'USD/MWh', '1 MW', 'Palo Verde Day-Ahead Off-Peak Fixed Price Future', True),
    "0643DB": (6590428, 1859, 765, 'USD/MWh', '1 MW', 'PJM Western Hub Day-Ahead Off-Peak Fixed Price Future', True),
    "0643DC": (6590366, 1858, 301, 'USD/MWh', '1 MW', 'PJM Western Hub Day-Ahead Peak Fixed Price Future', True),
    "0643DF": (6590369, 1460, 1146, 'USD/MWh', '1 MW', 'PJM Western Hub Real-Time Peak (1 MW) Fixed Price Future', True),
    "0643HS": (69723194, 21743, 24527, 'USD/MWh', '1 MW', 'CAISO SP-15 Day-Ahead Peak HE 0900-1600 Fixed Price Future', True),
    "0643IB": (71544051, 23390, 25696, 'USD/MWh', '16 MWh', 'ERCOT North 345KV Hub Real-Time Peak Daily Mini Fixed Price Future', True),
    "0643ID": (71085647, 22288, 24966, 'USD/MWh', '1 MW', 'ERCOT North 345KV Hub Real-Time Peak 2x16 Fixed Price Future', True),
    "0643IK": (73051364, 24238, 26248, 'USD/MWh', '1 MW', 'ERCOT North 345KV Real-Time 7x8 Fixed Price Future', True),
    "0643IL": (73051365, 24239, 26249, 'USD/MWh', '1 MW', 'ERCOT Houston 345KV Real-Time 7x8 Fixed Price Future', True),
    "064IBM": (82270922, 27024, 28375, 'USD/MWh', '1 MW', 'ERCOT North 345KV Hub Real-Time Peak 7x16 Fixed Price Future', True),
    "066391": (57250496, 19095, 22097, 'USD/t', '100 metric tonnes', 'Propane, Argus CIF ARA Mini Future', True),
    "066393": (57250503, 19102, 22166, 'USD/t', '100 metric tonnes', 'Propane, Argus Far East Index (AFEI) Mini Future', True),
    "06639H": (57250502, 19101, 22165, 'USD/t', '100 metric tonnes', 'Propane, Argus Saudi CP Mini Future', True),
    "06639W": (53168963, 18424, 21056, 'USD/t', '1,000 metric tonnes', 'Propane, OPIS Mt. Belvieu TET vs Propane, Far East Index (AFEI) Future', True),
    "066411": (6590282, 1900, 1853, 'USD/t', '1,000 metric tonnes', 'Propane, Argus CIF ARA Future', True),
    "066412": (6590319, 3262, 3993, 'USD/t', '1,000 metric tonnes', 'Propane, Argus Far East Index (AFEI) vs Propane, Argus CIF ARA Future', True),
    "066413": (6590281, 2447, 2681, 'USD/t', '1,000 metric tonnes', 'Propane, Argus Far East Index (AFEI) Future', True),
    "066416": (6590286, 1507, 1309, 'USD/gal', '1,000 barrels', 'Ethane, OPIS Mt. Belvieu Non-TET Future', True),
    "066418": (6590290, 1634, 1514, 'USD/gal', '1,000 barrels', 'Isobutane, OPIS Mt. Belvieu Non-TET Future', True),
    "06641A": (6590309, 1635, 1515, 'USD/gal', '1,000 barrels', 'Natural Gasoline, OPIS Mt. Belvieu Non-TET Future', True),
    "06641D": (6590306, 1633, 1513, 'USD/gal', '1,000 barrels', 'Normal Butane, OPIS Mt. Belvieu Non-TET Future', True),
    "06641E": (6590312, 1637, 1517, 'USD/gal', '1,000 barrels', 'Propane, OPIS Conway In-Well Future', True),
    "06641F": (6590315, 1899, 1852, 'USD/gal', '1,000 barrels', 'Propane, OPIS Mt. Belvieu Non-TET Future', True),
    "06641G": (6590314, 1509, 1310, 'USD/gal', '1,000 barrels', 'Propane, OPIS Mt. Belvieu TET Future', True),
    "06641H": (6590316, 2448, 2682, 'USD/t', '1,000 metric tonnes', 'Propane, Argus Saudi CP Future', True),
    "06739C": (67689141, 20448, 23525, 'USD/bbl', '1,000 barrels', 'Crude Diff - Argus WCS (Houston) Crude Oil Trade Month Future', True),
    "06742G": (27066814, 5027, 8345, 'USD/bbl', '1,000 barrels', 'Crude Diff - ICE WCS 1A Index Future', True),
    "06742T": (31687075, 5716, 9019, 'USD/bbl', '1,000 barrels', 'Crude Diff - ICE SW 1a Index Future', True),
    "06743A": (27066813, 5025, 8343, 'USD/bbl', '1,000 barrels', 'Condensate Diff - ICE C5 1A Index Future', True),
    "135731": (251, 1092, 1051, 'CAD/t', '1 contract = 20 tonnes.', 'Canola Futures', False),
}

# code: (Yahoo root, exchange suffix, unit, Yahoo lists month contracts)
YAHOO_PRODUCTS: dict[str, tuple] = {
    "088695": ("MGC", "CMX", "USD/t oz", True), "023A55": ("HH", "NYM", "USD/MMBtu", True), "023A56": ("HP", "NYM", "USD/MMBtu", True),
    "03565B": ("NN", "NYM", "USD/MMBtu", True), "03565C": ("NPG", "NYM", "USD/MMBtu", True), "025651": ("CU", "NYM", "USD/gal", True),
    "052645": ("DY", "CME", "US¢/lb", True), "06665O": ("B0", "NYM", "USD/gal", True), "191693": ("AUP", "CMX", "USD/lb", True),
    "192691": ("EHR", "CMX", "EUR/t", True), "0676A5": ("HTT", "NYM", "USD/bbl", False), "067A71": ("WTT", "NYM", "USD/bbl", False),
    "188691": ("COB", "CMX", "USD/lb", False), "189691": ("LTH", "CMX", "USD/kg", False), "191696": ("EDP", "CMX", "USD/t", False),
    "037021": ("CPO", "CME", "USD/t", False), "022A13": ("LT", "NYM", "USD/gal", False),
}

_CME = ("CME Group bloqueia o acesso automatizado às suas cotações e o Yahoo não lista este contrato",
        "CME Group blocks automated access to its quotes and Yahoo does not list this contract")
NO_FREE: dict[str, tuple[str, str]] = {
    "NODAL": ("Nodal Exchange: os ajustes só saem num relatório diário protegido por captcha; não há fonte gratuita automática",
              "Nodal Exchange: settlements are only in a captcha-protected daily report; no free automated source"),
    "NYMEX": _CME, "COMEX": _CME, "CME": _CME, "CBOT": _CME,
    "MIAX": ("MIAX Futures mostra cotações com atraso só num widget licenciado (dxFeed) e o Yahoo não lista o contrato",
             "MIAX Futures shows delayed quotes only in a licensed web widget (dxFeed) and Yahoo does not list the contract"),
    "ICEE": ("O agregado da CFTC não corresponde a um único produto da ICE", "The CFTC aggregate does not match a single ICE product"),
}
_NONE = ("Sem fonte gratuita conhecida", "No known free source")


def no_free(code: str, src: str) -> tuple[str, str]:
    return NO_FREE.get(src, _NONE)


# ------------------------------------------------------------------ ICE

def choose(rows: list[dict], today: date, prompt: bool) -> dict | None:
    """The reference contract of a product: the first one not ended; for averaging contracts (prompt) the first month after
    the running one (the running month is half priced by then); strips that are not months only when there are no months
    (daily products: "Next Day")."""
    day = today.isoformat()
    live = [r for r in rows if not r.get("end") or r["end"] >= day]
    months = sorted((r for r in live if r.get("month")), key=lambda r: r["month"])
    if prompt:
        months = [r for r in months if r["month"] > day[:7]] or months
    pool = months or live
    return pool[0] if pool else None


def ice_quote(code: str, today: date) -> dict:
    """{value, prev, date, kind, contract} of one ICE product (value None when its contract has no price at all)."""
    page, pid, hub, *_, prompt = ICE_PRODUCTS[code]
    c = choose(icefut.contracts(pid, hub), today, prompt)
    if not c:
        raise SourceError(icefut.SOURCE, f"{code}: nenhum contrato listado / no listed contract")
    out = {"value": None, "prev": None, "date": None, "kind": None, "contract": c["strip"], "page": page}
    if c["last"] is not None and c["date"] and c["date"] >= (today - timedelta(days=RECENT_DAYS)).isoformat():
        return {**out, "value": c["last"], "prev": c["prev"], "date": c["date"], "kind": "last"}
    bars = icefut.history(c["market_id"]) if c.get("market_id") else []
    if bars:
        return {**out, "value": bars[-1][1], "prev": bars[-2][1] if len(bars) > 1 else None, "date": bars[-1][0], "kind": "settle"}
    if c["last"] is not None:
        return {**out, "value": c["last"], "prev": c["prev"], "date": c["date"], "kind": "last"}
    return out


def _key(code: str) -> str:
    _, pid, hub, *_ = ICE_PRODUCTS[code]
    return f"{KEY}:{pid}:{hub}"


_lock = threading.Lock()
_state = {"running": False, "cool": 0.0, "error": None, "todo": 0}


def stored() -> tuple[dict[str, dict], list[str]]:
    """({code: quote} of what is stored, [codes missing or older than TTL], missing ones first)."""
    got, due, old = {}, [], []
    for code in ICE_PRODUCTS:
        hit = kvcache.peek(_key(code))
        if hit is None:
            due.append(code)
            continue
        data, ingested, age = hit
        if isinstance(data, dict) and data.get("value") is not None:
            got[code] = {**data, "ingested_at": ingested}
        if age >= TTL:
            old.append((age, code))
    return got, due + [c for _, c in sorted(old, reverse=True)]


def kick(due: list[str]) -> None:
    """Start the background refresh of `due` unless one runs, ICE asked to wait, or this is a test / fixtures run."""
    if not due or not BACKGROUND or config.MODE == "fixtures":
        return
    with _lock:
        if _state["running"] or time.time() < _state["cool"]:
            return
        _state.update(running=True, todo=len(due))
    threading.Thread(target=_run, args=(list(due),), daemon=True, name="comm-ice-quotes").start()


def _run(due: list[str]) -> None:
    try:
        for code in due:
            def fetch(code=code):
                try:
                    return ice_quote(code, date.today())
                except SourceError as e:
                    if e.status == 429 or e.retry_after:
                        raise
                    return {"value": None, "error": str(e)}  # kept for TTL: a broken product is not asked again at once
            try:
                kvcache.cached(_key(code), TTL, fetch)
                _state["error"] = None
            except SourceError as e:
                _state.update(cool=time.time() + (e.retry_after or COOL), error=str(e))
                break
            _state["todo"] = max(0, _state["todo"] - 1)
            time.sleep(GAP)
    finally:
        with _lock:
            _state.update(running=False, todo=0)


def status() -> dict:
    """{loading: products left in the running refresh, error: ICE's last refusal (while the pause lasts)}."""
    return {"loading": _state["todo"] if _state["running"] else 0, "error": _state["error"] if time.time() < _state["cool"] else None}


# ------------------------------------------------------------------ Yahoo

def yahoo_symbols(today: date) -> tuple[list[str], list[str]]:
    """([continuous "=F" symbols], [month contracts of the next four months]) of the Yahoo-quoted products."""
    fronts, months = [], []
    for root, sfx, _, has_months in YAHOO_PRODUCTS.values():
        fronts.append(f"{root}=F")
        if has_months:
            for k in range(4):
                y, m = divmod(today.year * 12 + today.month - 1 + k, 12)
                months.append(yahoofut.symbol(root, sfx, y, m + 1))
    return list(dict.fromkeys(fronts)), list(dict.fromkeys(months))


def yahoo_quote(code: str, q: dict, spark: dict, today: date) -> dict | None:
    """{value, prev, date, kind, contract} or {"value": None, "seen": last date} for one Yahoo product: the continuous line when
    it traded in the last days, else the first month contract settled in the last FRESH_DAYS, else an older continuous print
    (up to OLD_DAYS, marked stale)."""
    root, sfx, _, has_months = YAHOO_PRODUCTS[code]
    recent, fresh, old = ((today - timedelta(days=n)).isoformat() for n in (RECENT_DAYS, FRESH_DAYS, OLD_DAYS))
    front = q.get(f"{root}=F")
    if front and front.get("last") is not None and (front.get("date") or "") >= recent:
        return {"value": front["last"], "prev": front.get("prev"), "date": front["date"], "kind": "last", "contract": front.get("name")}
    if has_months:
        for s in sorted((s for s in spark if s.startswith(root) and s[len(root):len(root) + 1] in yahoofut.MONTHS
                         and s.endswith(f".{sfx}") and len(s) == len(root) + 3 + len(sfx) + 1), key=yahoofut.month_of):
            bars = spark[s].get("bars") or []
            if bars and bars[-1][0] >= fresh:
                return {"value": bars[-1][1], "prev": bars[-2][1] if len(bars) > 1 else None, "date": bars[-1][0], "kind": "settle",
                        "contract": s.partition(".")[0]}
    if front and front.get("last") is not None and (front.get("date") or "") >= old:
        return {"value": front["last"], "prev": front.get("prev"), "date": front["date"], "kind": "last", "contract": front.get("name")}
    return {"value": None, "seen": (front or {}).get("date")}


# ------------------------------------------------------------------ catalogue rows

def extra(today: date, q: dict, spark: dict, ice_got: dict, loading: bool = False) -> dict[str, dict]:
    """{CFTC code: {value, prev, date, kind, contract, source, unit, size} or {value None, note [pt, en]}} for every mapped
    product. ice_got: stored() quotes; loading: the ICE refresh has products still to read."""
    out: dict[str, dict] = {}
    for code, (_, _, _, unit, size, name, _) in ICE_PRODUCTS.items():
        x = ice_got.get(code)
        if x and x.get("value") is not None:
            out[code] = {**x, "contract": f"{name} · {x.get('contract')}", "source": icefut.LABEL, "unit": unit, "size": size}
        elif loading:
            out[code] = {"value": None, "note": ["Cotação da ICE sendo lida em segundo plano", "ICE quote being read in the background"]}
        else:
            out[code] = {"value": None, "note": [f"A ICE lista o produto ({name}), mas sem negócio nem ajuste recente",
                                                  f"ICE lists the product ({name}) but with no recent trade or settlement"]}
    for code, (_, _, unit, _) in YAHOO_PRODUCTS.items():
        x = yahoo_quote(code, q, spark, today)
        if x and x.get("value") is not None:
            out[code] = {**x, "source": yahoofut.LABEL, "unit": unit}
        elif x and x.get("seen"):
            out[code] = {"value": None, "note": [f"O Yahoo lista o contrato, mas o último negócio é de {x['seen']}",
                                                  f"Yahoo lists the contract, but its last trade is from {x['seen']}"]}
        else:
            out[code] = {"value": None, "note": ["Yahoo: sem cotação deste contrato agora", "Yahoo: no quote of this contract right now"]}
    return out
