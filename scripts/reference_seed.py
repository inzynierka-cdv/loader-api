"""Build the seed data of migration 023 (sql/migrations/023_reference_data.sql) from official files and check them
against each other. Run it again when GUS or Eurostat publish new versions, then write a new migration.

Inputs (download them yourself, each into its own folder):
- GUS "Klasyfikacja NUTS w Polsce" (stat.gov.pl, klasyfikacja-nuts-w-polsce-2003-2024.xls), dumped to text as
  tab-separated rows with a "=== <sheet>" line before each sheet (any xls reader will do);
- the "PL" sheet of Eurostat's LAU-NUTS table (EU-27-LAU-2025-NUTS-2024.xlsx), as tab-separated rows;
- the TERC ZIP from eteryt.stat.gov.pl ("TERC urzędowy").

Usage: python -I scripts/reference_seed.py <nuts.txt> <pl.tsv> <terc.zip> <out.sql>
The output holds three VALUES blocks: NUTS units, county -> NUTS 3, gminy the aid map lists by name.
"""

import collections
import csv
import io
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
nuts_txt, lau_tsv, terc_zip, out_sql = sys.argv[1:5]

# --- NUTS 2 and 3 names (GUS, sheet "NUTS 2016, 2021 i 2024")
nuts: dict[str, tuple[str, int]] = {}
in_sheet = False
for line in open(nuts_txt, encoding="utf-8"):
    if line.startswith("=== "):
        in_sheet = line.startswith("=== NUTS 2016, 2021 i 2024")
        continue
    if not in_sheet:
        continue
    cells = line.rstrip("\n").split("\t")
    code = cells[0]
    if not code.startswith("PL") or code.startswith("PLZ"):
        continue
    if len(code) == 4 and cells[2]:
        nuts[code] = (cells[2], 2)
    elif len(code) == 5 and cells[3]:
        nuts[code] = (cells[3], 3)
assert sum(1 for _, level in nuts.values() if level == 2) == 17, nuts
assert sum(1 for _, level in nuts.values() if level == 3) == 73

# --- TERC
with zipfile.ZipFile(terc_zip) as archive:
    name = next(n for n in archive.namelist() if n.endswith(".csv"))
    terc = list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8-sig")), delimiter=";"))
gminy = {r["WOJ"] + r["POW"] + r["GMI"]: r for r in terc if r["GMI"] and r["RODZ"] in ("1", "2", "3")}
powiaty = {r["WOJ"] + r["POW"]: r for r in terc if r["POW"] and not r["GMI"]}
assert len(powiaty) == 380, len(powiaty)

# --- Eurostat LAU: gmina -> NUTS 3
lau_rows = [line.rstrip("\n").split("\t") for line in open(lau_tsv, encoding="utf-8")][1:]
powiat_nuts: dict[str, set[str]] = collections.defaultdict(set)
lau_keys = set()
renamed: list[tuple[str, str, str]] = []
for row in lau_rows:
    nuts3, code, lau_name = row[1], row[2], row[4]
    # NTS code: 1, macroregion (3), voivodeship (2), subregion (3), powiat (2), gmina (2)
    assert len(code) == 13, code
    key = code[4:6] + code[9:11] + code[11:13]
    pow3 = "x" + code[9:11]
    woj = code[4:6]
    assert key not in lau_keys, key
    lau_keys.add(key)
    assert nuts3 in nuts, nuts3
    assert key in gminy, (key, lau_name)
    if gminy[key]["NAZWA"] != lau_name:
        renamed.append((key, lau_name, gminy[key]["NAZWA"]))
    powiat_nuts[woj + pow3[1:]].add(nuts3)
print("renamed (LAU 2025 -> TERC 2026):", renamed)
assert len(renamed) < 10
print("TERC gminy without LAU:", [(k, gminy[k]["NAZWA"]) for k in sorted(set(gminy) - lau_keys)])
print("LAU without TERC:", sorted(lau_keys - set(gminy)))
split = {p: n for p, n in powiat_nuts.items() if len(n) != 1}
assert not split, split
missing = set(powiaty) - set(powiat_nuts)
assert not missing, missing

# --- Gminy listed by name in the aid map (Dz.U. 2026 poz. 1117, annex)
LODZ = ("Wola Krzysztoporska, Rozprza, Bełchatów, Drużbice, Kleszczów, Kluki, Rusiec, Szczerców, Zelów, Gorzkowice, "
        "Dobryszyce, Gomunice, Kamieńsk, Lgota Wielka, Ładzice, Radomsko, Działoszyn, Kiełczygłów, Nowa Brzeźnica, "
        "Pajęczno, Rząśnia, Siemkowice, Strzelce Wielkie, Sulmierzyce, Czarnożyły, Konopnica, Osjaków, Ostrówek, "
        "Wieluń, Wierzchlas, Widawa, Złoczew").split(", ")
LODZ_CITIES = ["Piotrków Trybunalski", "Bełchatów", "Radomsko"]
EAST = ("Serock, Dobre, Kałuszyn, Latowicz, Mrozy, Siennica, Kołbiel, Osieck, Sobienie-Jeziory, Dąbrówka, Jadów, "
        "Strachówka, Tłuszcz").split(", ")
WEST = ("Baranów, Błonie, Góra Kalwaria, Grodzisk Mazowiecki, Jaktorów, Kampinos, Leoncin, Leszno, Nasielsk, Prażmów, "
        "Tarczyn, Zakroczym, Żabia Wola").split(", ")


def nuts3_of(key: str) -> str:
    return next(iter(powiat_nuts[key[:4]]))


def find(name: str, rodz: tuple[str, ...], within) -> str:
    found = [k for k, r in gminy.items() if r["NAZWA"] == name and r["RODZ"] in rodz and within(k)]
    assert len(found) == 1, (name, found)
    return found[0]


aid_gminy = []
for name in LODZ:
    # "gminy" Bełchatów and Radomsko are the rural ones; the towns are listed as "miasta"
    aid_gminy.append(("I.15", find(name, ("2", "3"), lambda k: k[:2] == "10"), name))
for name in LODZ_CITIES:
    aid_gminy.append(("I.15", find(name, ("1",), lambda k: k[:2] == "10"), name))
for name in EAST:
    aid_gminy.append(("II.3", find(name, ("1", "2", "3"), lambda k: nuts3_of(k) == "PL912"), name))
for name in WEST:
    aid_gminy.append(("II.4", find(name, ("1", "2", "3"), lambda k: nuts3_of(k) == "PL913"), name))
lodz_codes = {code for row, code, _ in aid_gminy if row == "I.15"}
assert len(lodz_codes) == 35

with open(out_sql, "w", encoding="utf-8", newline="\n") as out:
    out.write("-- NUTS\n")
    out.write(",\n".join(f"    ('{c}', '{n}', {lvl})" for c, (n, lvl) in sorted(nuts.items())) + ";\n\n")
    out.write("-- powiat -> NUTS 3\n")
    out.write(",\n".join(
        f"    ('{p}', '{next(iter(n))}')" for p, n in sorted(powiat_nuts.items())
    ) + ";\n\n")
    out.write("-- aid map gminy\n")
    out.write(",\n".join(f"    ('{row}', '{code}', '{name}')" for row, code, name in aid_gminy) + ";\n")
print("ok", len(nuts), len(powiat_nuts), len(aid_gminy))
