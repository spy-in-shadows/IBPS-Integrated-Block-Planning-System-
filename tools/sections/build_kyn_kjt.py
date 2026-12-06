"""Build data/sections/KYN-KJT.json from public train timings transcribed by hand (P29).

Source: the "trains between stations" pages of erail.in, read on 6 Dec 2026 (the pages
show no "as of" date; their date selector was set to that day):

  KYN -> KJT  https://erail.in/trains-between-stations/kalyan-jn-KYN/karjat-KJT
  KJT -> KYN  https://erail.in/trains-between-stations/karjat-KJT/kalyan-jn-KYN
  TNA -> LNL  https://erail.in/trains-between-stations/thane-TNA/lonavala-LNL
  LNL -> TNA  https://erail.in/trains-between-stations/lonavala-LNL/thane-TNA
  DR  -> LNL  https://erail.in/trains-between-stations/dadar-DR/lonavala-LNL
  LNL -> DR   https://erail.in/trains-between-stations/lonavala-LNL/dadar-DR

Only facts are kept: train number, name as shown, and the published time at the stations
named. The rows below are a hand transcription, not a copy of the pages. Rules (also
written into the JSON so the data carries its own caveats):

1. A train that stops at both KYN and KJT keeps its published KYN and KJT times.
2. A train that passes KYN or KJT without stopping gets its time there by linear
   interpolation on approximate chainage between the two published stops around it
   (timing = "interpolated"). Real passing times differ (dwell times, the slower ghat),
   so these are approximations.
3. Left out: trains whose Mumbai-side station is Vasai Road (BSR) or Panvel (PNVL),
   assumed to run via the Karjat-Panvel line and not over KYN-KJT; temporary specials
   (numbers starting 0).
4. Listings of one service class with times at most 1 min apart are one path: either non-daily trains sharing a path
   (days of running were not recoverable from the page text) or the same local listed
   under two numbers (two trains of one service cannot run 0-1 min apart on one line). One entry is
   kept, the others are named in `shares_path_with`. A path whose days of running are
   unknown is assumed to run every day (`days = "assumed_daily"`).
5. Service class from the number: 5-digit 95xxx/96xxx = suburban EMU local; others =
   mail/express (superfast included). No Vande Bharat, Rajdhani, Shatabdi or Duronto
   path over KYN-KJT appeared in these listings, so no train in the file is premium.

Run from the repo root:  python3 tools/sections/build_kyn_kjt.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "sections" / "KYN-KJT.json"

# Approximate chainage in km from CSMT (station positions along the Central line).
KM = {"CSMT": 0.0, "DR": 9.0, "LTT": 15.0, "TNA": 33.9, "KYN": 53.7, "KJT": 100.1, "LNL": 127.9}

SOURCES = {
    "KYN-KJT": "https://erail.in/trains-between-stations/kalyan-jn-KYN/karjat-KJT",
    "KJT-KYN": "https://erail.in/trains-between-stations/karjat-KJT/kalyan-jn-KYN",
    "TNA-LNL": "https://erail.in/trains-between-stations/thane-TNA/lonavala-LNL",
    "LNL-TNA": "https://erail.in/trains-between-stations/lonavala-LNL/thane-TNA",
    "DR-LNL": "https://erail.in/trains-between-stations/dadar-DR/lonavala-LNL",
    "LNL-DR": "https://erail.in/trains-between-stations/lonavala-LNL/dadar-DR",
}

# (number, name as shown, from station, time, to station, time, days, source page)
# days: "D" = daily on the page, "?" = not recoverable.
DN_ROWS = [
    ("96109", "", "KYN", "12:39", "KJT", "13:31", "D", "KYN-KJT"),
    ("95005", "", "KYN", "13:25", "KJT", "14:17", "D", "KYN-KJT"),
    ("11075", "CSMT CHENNAI EXP", "KYN", "13:40", "KJT", "14:20", "D", "KYN-KJT"),
    ("22159", "CSMT CHENNAI EXP", "KYN", "13:40", "KJT", "14:20", "D", "KYN-KJT"),
    ("95119", "", "KYN", "14:24", "KJT", "15:15", "D", "KYN-KJT"),
    ("95121", "", "KYN", "14:43", "KJT", "15:35", "D", "KYN-KJT"),
    ("11019", "KONARK EXPRESS", "KYN", "14:58", "KJT", "15:36", "D", "KYN-KJT"),
    ("95123", "", "KYN", "15:51", "KJT", "16:42", "D", "KYN-KJT"),
    ("17613", "PNVL NED EXPRESS", "PNVL", "16:00", "KJT", "16:48", "D", "KYN-KJT"),
    ("95007", "", "KYN", "16:18", "KJT", "17:10", "D", "KYN-KJT"),
    ("12125", "PRAGATI EXPRESS", "CSMT", "16:25", "KJT", "18:05", "D", "KYN-KJT"),
    ("11435", "PRAGATI EXPRESS", "CSMT", "16:25", "KJT", "18:05", "D", "KYN-KJT"),
    ("95125", "", "KYN", "16:42", "KJT", "17:37", "D", "KYN-KJT"),
    ("12123", "DECCAN QUEEN", "CSMT", "17:10", "KJT", "18:33", "D", "KYN-KJT"),
    ("95127", "", "KYN", "17:34", "KJT", "18:24", "D", "KYN-KJT"),
    ("96111", "", "KYN", "18:23", "KJT", "19:14", "D", "KYN-KJT"),
    ("95009", "", "KYN", "18:38", "KJT", "19:27", "D", "KYN-KJT"),
    ("11009", "SINHAGAD EXP", "KYN", "18:50", "KJT", "19:28", "D", "KYN-KJT"),
    ("95129", "", "KYN", "19:23", "KJT", "20:13", "D", "KYN-KJT"),
    ("95131", "", "KYN", "20:00", "KJT", "20:52", "D", "KYN-KJT"),
    ("96117", "KJT LOCAL", "KYN", "20:39", "KJT", "21:30", "D", "KYN-KJT"),
    ("96113", "", "KYN", "20:41", "KJT", "21:32", "D", "KYN-KJT"),
    ("95133", "", "KYN", "20:57", "KJT", "21:51", "D", "KYN-KJT"),
    ("17411", "MAHALAXMI EXP", "KYN", "21:10", "KJT", "22:07", "D", "KYN-KJT"),
    ("16331", "TRIVANDRAM EXP", "KYN", "21:30", "KJT", "22:28", "?", "KYN-KJT"),
    ("95011", "", "KYN", "21:49", "KJT", "22:40", "D", "KYN-KJT"),
    ("22107", "CSMT LATUR EXP", "KYN", "21:55", "KJT", "22:42", "?", "KYN-KJT"),
    ("11005", "PUDUCHERRY EXP", "KYN", "22:10", "KJT", "22:57", "?", "KYN-KJT"),
    ("95135", "", "KYN", "22:31", "KJT", "23:22", "D", "KYN-KJT"),
    ("95013", "", "KYN", "23:06", "KJT", "23:57", "D", "KYN-KJT"),
    ("96019", "", "KYN", "23:58", "KJT", "00:49", "D", "KYN-KJT"),
    ("16554", "LTT SMVB EXP", "KYN", "00:05", "KJT", "00:55", "?", "KYN-KJT"),
    ("95015", "", "KYN", "00:21", "KJT", "01:11", "D", "KYN-KJT"),
    ("96119", "CSTM KJT LOCAL", "KYN", "00:57", "KJT", "01:48", "D", "KYN-KJT"),
    ("96115", "", "KYN", "00:58", "KJT", "01:49", "D", "KYN-KJT"),
    ("96101", "", "KYN", "01:40", "KJT", "02:33", "D", "KYN-KJT"),
    ("96103", "", "KYN", "05:34", "KJT", "06:25", "D", "KYN-KJT"),
    ("95001", "", "KYN", "05:53", "KJT", "06:43", "D", "KYN-KJT"),
    ("22944", "INDB DAUND EXP", "KYN", "06:00", "KJT", "06:53", "D", "KYN-KJT"),
    ("96105", "", "KYN", "06:01", "KJT", "06:52", "D", "KYN-KJT"),
    ("96107", "", "KYN", "06:16", "KJT", "07:08", "D", "KYN-KJT"),
    ("22105", "INDRAYANI EXP", "KYN", "06:35", "KJT", "07:13", "D", "KYN-KJT"),
    ("95101", "", "KYN", "06:50", "KJT", "07:43", "D", "KYN-KJT"),
    ("95103", "", "KYN", "07:15", "KJT", "08:08", "D", "KYN-KJT"),
    ("95105", "", "KYN", "07:51", "KJT", "08:44", "D", "KYN-KJT"),
    ("11007", "DECCAN EXPRESS", "KYN", "07:55", "KJT", "08:42", "D", "KYN-KJT"),
    ("95003", "", "KYN", "08:35", "KJT", "09:25", "D", "KYN-KJT"),
    ("95107", "", "KYN", "09:19", "KJT", "10:12", "D", "KYN-KJT"),
    ("95109", "", "KYN", "10:04", "KJT", "10:54", "D", "KYN-KJT"),
    ("95111", "", "KYN", "10:38", "KJT", "11:28", "D", "KYN-KJT"),
    ("95113", "", "KYN", "11:04", "KJT", "11:55", "D", "KYN-KJT"),
    ("95115", "", "KYN", "11:40", "KJT", "12:32", "D", "KYN-KJT"),
    ("95117", "", "KYN", "12:17", "KJT", "13:08", "D", "KYN-KJT"),
    ("16351", "NAGARCOIL EXP", "KYN", "21:30", "KJT", "22:28", "?", "KYN-KJT"),
    ("20615", "LTT NCJ SF EXP", "KYN", "21:30", "KJT", "22:28", "?", "KYN-KJT"),
    ("16339", "NAGARCOIL EXP", "KYN", "21:30", "KJT", "22:28", "?", "KYN-KJT"),
    ("11021", "DADAR TEN EXP", "KYN", "22:10", "KJT", "22:57", "?", "KYN-KJT"),
    ("11089", "BGKT PUNE EXP", "KYN", "04:25", "KJT", "05:28", "?", "KYN-KJT"),
    ("22101", "LTT MADURAI EXP", "KYN", "14:05", "KJT", "14:48", "?", "KYN-KJT"),
    ("22143", "CSMT BIDAR EXP", "KYN", "21:55", "KJT", "22:42", "?", "KYN-KJT"),
    ("11091", "BHUJ PUNE SPL", "KYN", "04:25", "KJT", "05:28", "?", "KYN-KJT"),
    ("11035", "SHARAVATI EXP", "KYN", "22:10", "KJT", "22:57", "?", "KYN-KJT"),
    ("22185", "ADI PUNE SF", "KYN", "04:25", "KJT", "05:28", "?", "KYN-KJT"),
    ("11087", "VERAVAL PUNE EXP", "KYN", "04:25", "KJT", "05:28", "?", "KYN-KJT"),
    # Expresses that stop at neither KYN nor KJT, or at only one of them (TNA/DR pages).
    ("17222", "LTT COA EXPRESS", "LTT", "13:15", "LNL", "15:28", "?", "TNA-LNL"),
    ("22732", "HYDERABAD EXP", "CSMT", "14:10", "LNL", "16:43", "D", "TNA-LNL"),
    ("17082", "HYDERABAD EXP", "CSMT", "14:10", "LNL", "16:43", "D", "TNA-LNL"),
    ("12163", "LTT MAS EXP", "LTT", "18:30", "LNL", "20:56", "D", "DR-LNL"),
    ("17318", "DR HUBBALLI EXP", "DR", "20:05", "LNL", "23:00", "D", "DR-LNL"),
    ("11139", "CSMT HPT EXP", "TNA", "21:55", "LNL", "23:51", "D", "TNA-LNL"),
    ("11063", "CSMT MS MAIL", "TNA", "22:52", "LNL", "01:35", "D", "TNA-LNL"),
    ("22157", "CSMT MS SF MAIL", "TNA", "22:52", "LNL", "01:35", "D", "TNA-LNL"),
    ("11027", "DR SATARA EXP", "TNA", "00:20", "LNL", "02:15", "?", "TNA-LNL"),
    ("11041", "DR SNSI EXP", "TNA", "00:20", "LNL", "02:15", "?", "TNA-LNL"),
    ("18520", "LTT VSKP EXPRESS", "LTT", "06:55", "LNL", "09:13", "D", "TNA-LNL"),
    ("12127", "INTERCITY EXP", "TNA", "07:10", "LNL", "08:48", "D", "TNA-LNL"),
    ("11301", "UDYAN EXPRESS", "CSMT", "07:55", "LNL", "10:33", "D", "TNA-LNL"),
    ("11029", "KOYNA EXPRESS", "TNA", "09:15", "LNL", "11:08", "D", "TNA-LNL"),
    ("11017", "LTT KARAIKAL EXP", "TNA", "13:38", "LNL", "15:28", "?", "TNA-LNL"),
    ("12297", "PUNE DURONTO", "BSR", "03:45", "LNL", "06:17", "?", "TNA-LNL"),
    ("01163", "LTT MAS SPECIAL", "TNA", "01:23", "LNL", "03:35", "?", "TNA-LNL"),
]

UP_ROWS = [
    ("95126", "", "KJT", "13:00", "KYN", "13:51", "D", "KJT-KYN"),
    ("96108", "", "KJT", "13:27", "KYN", "14:18", "D", "KJT-KYN"),
    ("95128", "", "KJT", "13:55", "KYN", "14:45", "D", "KJT-KYN"),
    ("95008", "", "KJT", "14:14", "KYN", "15:04", "D", "KJT-KYN"),
    ("95130", "", "KJT", "15:26", "KYN", "16:16", "D", "KJT-KYN"),
    ("95132", "", "KJT", "16:00", "KYN", "16:52", "D", "KJT-KYN"),
    ("95010", "", "KJT", "16:57", "KYN", "17:48", "D", "KJT-KYN"),
    ("11008", "DECCAN EXPRESS", "KJT", "17:15", "KYN", "17:58", "D", "KJT-KYN"),
    ("95134", "", "KJT", "17:33", "KYN", "18:23", "D", "KJT-KYN"),
    ("22943", "DAUND INDORE EXP", "KJT", "17:40", "KYN", "18:22", "D", "KJT-KYN"),
    ("95136", "", "KJT", "17:56", "KYN", "18:47", "D", "KJT-KYN"),
    ("95012", "", "KJT", "18:28", "KYN", "19:19", "D", "KJT-KYN"),
    ("95138", "", "KJT", "18:40", "KYN", "19:30", "D", "KJT-KYN"),
    ("16553", "SMVB LTT EXP", "KJT", "18:40", "KYN", "19:27", "?", "KJT-KYN"),
    ("95140", "", "KJT", "19:43", "KYN", "20:33", "D", "KJT-KYN"),
    ("22106", "INDRAYANI EXP", "KJT", "20:15", "KYN", "20:50", "D", "KJT-KYN"),
    ("95142", "", "KJT", "20:38", "KYN", "21:31", "D", "KJT-KYN"),
    ("95144", "", "KJT", "21:10", "KYN", "22:00", "D", "KJT-KYN"),
    ("11090", "PUNE BGKT EXP", "KJT", "21:40", "KYN", "22:22", "?", "KJT-KYN"),
    ("96112", "KJT CSTM LOCAL", "KJT", "21:43", "KYN", "22:33", "D", "KJT-KYN"),
    ("96110", "", "KJT", "21:43", "KYN", "22:33", "D", "KJT-KYN"),
    ("95146", "", "KJT", "22:03", "KYN", "22:53", "D", "KJT-KYN"),
    ("96020", "", "KJT", "22:41", "KYN", "23:34", "D", "KJT-KYN"),
    ("96102", "", "KJT", "02:30", "KYN", "03:21", "D", "KJT-KYN"),
    ("96104", "", "KJT", "03:35", "KYN", "04:25", "D", "KJT-KYN"),
    ("96106", "", "KJT", "04:27", "KYN", "05:18", "D", "KJT-KYN"),
    ("95102", "", "KJT", "04:53", "KYN", "05:43", "D", "KJT-KYN"),
    ("17412", "MAHALAXMI EXP", "KJT", "05:10", "KYN", "05:57", "D", "KJT-KYN"),
    ("95002", "", "KJT", "05:20", "KYN", "06:10", "D", "KJT-KYN"),
    ("95104", "", "KJT", "05:50", "KYN", "06:40", "D", "KJT-KYN"),
    ("22144", "BIDR CSMT SF EXP", "KJT", "05:50", "KYN", "06:37", "?", "KJT-KYN"),
    ("95106", "", "KJT", "06:33", "KYN", "07:24", "D", "KJT-KYN"),
    ("95004", "", "KJT", "06:42", "KYN", "07:32", "D", "KJT-KYN"),
    ("95108", "", "KJT", "07:00", "KYN", "07:51", "D", "KJT-KYN"),
    ("95110", "", "KJT", "07:19", "KYN", "08:09", "D", "KJT-KYN"),
    ("17614", "NED PNVL EXP", "KJT", "07:36", "PNVL", "08:35", "D", "KJT-KYN"),
    ("95112", "", "KJT", "07:52", "KYN", "08:44", "D", "KJT-KYN"),
    ("11010", "SINHAGAD EXP", "KJT", "08:03", "KYN", "08:46", "D", "KJT-KYN"),
    ("95114", "", "KJT", "08:27", "KYN", "09:17", "D", "KJT-KYN"),
    ("95006", "", "KJT", "09:06", "KYN", "09:56", "D", "KJT-KYN"),
    ("12126", "PRAGATI EXPRESS", "KJT", "09:10", "CSMT", "11:25", "D", "KJT-KYN"),
    ("11436", "PRAGATI EXPRESS", "KJT", "09:10", "CSMT", "11:25", "D", "KJT-KYN"),
    ("95116", "", "KJT", "09:45", "KYN", "10:37", "D", "KJT-KYN"),
    ("95118", "", "KJT", "10:43", "KYN", "11:34", "D", "KJT-KYN"),
    ("95120", "", "KJT", "11:19", "KYN", "12:09", "D", "KJT-KYN"),
    ("95122", "", "KJT", "12:00", "KYN", "12:50", "D", "KJT-KYN"),
    ("95124", "", "KJT", "12:23", "KYN", "13:14", "D", "KJT-KYN"),
    ("11092", "PUNE BHUJ EXP", "KJT", "21:40", "KYN", "22:22", "?", "KJT-KYN"),
    ("22108", "LATUR CSMT EXP", "KJT", "05:50", "KYN", "06:37", "?", "KJT-KYN"),
    ("22186", "PUNE ADI SF EXP", "KJT", "21:40", "KYN", "22:22", "?", "KJT-KYN"),
    ("11088", "PUNE VRL EXP", "KJT", "21:40", "KYN", "22:22", "?", "KJT-KYN"),
    # Expresses that stop at neither KYN nor KJT, or at only one of them (TNA/DR pages).
    ("12164", "MAS LTT SF EXP", "LNL", "13:02", "LTT", "15:55", "D", "LNL-DR"),
    ("16332", "TVC LTT EXP", "LNL", "16:25", "LTT", "18:50", "?", "LNL-DR"),
    ("16352", "NCJ LTT EXPRESS", "LNL", "16:25", "LTT", "18:50", "?", "LNL-DR"),
    ("20616", "NCJ LTT SF EXP", "LNL", "16:25", "LTT", "18:50", "?", "LNL-DR"),
    ("11030", "KOYNA EXPRESS", "LNL", "17:15", "TNA", "19:07", "D", "LNL-TNA"),
    ("11302", "UDYAN EXP", "LNL", "17:25", "DR", "19:42", "D", "LNL-DR"),
    ("12128", "INTERCITY EXP", "LNL", "18:40", "TNA", "20:19", "D", "LNL-TNA"),
    ("11020", "KONARK EXPRESS", "LNL", "00:42", "TNA", "02:20", "D", "LNL-TNA"),
    ("11140", "HPT CSMT EXP", "LNL", "02:07", "TNA", "03:51", "D", "LNL-TNA"),
    ("11064", "MS CSMT EXP", "LNL", "02:52", "DR", "05:17", "D", "LNL-DR"),
    ("22158", "MS CSMT SF EXP", "LNL", "02:52", "DR", "05:17", "D", "LNL-DR"),
    ("11042", "SNSI DR EXP", "LNL", "03:52", "DR", "06:35", "?", "LNL-DR"),
    ("11028", "SATARA DR EXP", "LNL", "03:52", "DR", "06:35", "?", "LNL-DR"),
    ("17317", "UBL DR EXPRESS", "LNL", "04:14", "DR", "07:00", "D", "LNL-DR"),
    ("12124", "DECCAN QUEEN", "LNL", "08:07", "DR", "10:03", "D", "LNL-DR"),
    ("22731", "MUMBAI SF EXP", "LNL", "10:30", "DR", "12:42", "D", "LNL-DR"),
    ("17081", "MUMBAI EXP", "LNL", "10:30", "DR", "12:42", "D", "LNL-DR"),
    ("11018", "KIK LTT EXPRESS", "LNL", "17:55", "LTT", "20:30", "?", "LNL-DR"),
    ("17221", "COA LTT EXPRESS", "LNL", "08:51", "LTT", "11:15", "?", "LNL-DR"),
    ("12298", "ADI DURONTO", "LNL", "21:50", "BSR", "00:30", "?", "LNL-TNA"),
    ("01402", "KOP-CSMT SPL", "LNL", "00:52", "DR", "03:42", "?", "LNL-DR"),
]


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(total: float) -> str:
    total = int(round(total)) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def time_at(km: float, a_km: float, a_t: int, b_km: float, b_t: int) -> int:
    """Linear interpolation on chainage between two published stops (b after a in time)."""
    if b_t < a_t:
        b_t += 24 * 60
    return round(a_t + (km - a_km) / (b_km - a_km) * (b_t - a_t))


def build_direction(rows, direction: str):
    """Entries for one direction: section-end times, merged paths, exclusions."""
    entry_station, exit_station = ("KYN", "KJT") if direction == "DN" else ("KJT", "KYN")
    excluded, paths = [], {}
    for number, name, f_st, f_t, t_st, t_t, days, page in rows:
        if number.startswith("0"):
            excluded.append({"train_no": number, "name": name, "reason": "temporary special"})
            continue
        if f_st in ("BSR", "PNVL") or t_st in ("BSR", "PNVL"):
            excluded.append({
                "train_no": number, "name": name,
                "reason": f"Mumbai-side station {f_st if f_st in ('BSR', 'PNVL') else t_st}: assumed to run via "
                          "Karjat-Panvel, not over KYN-KJT",
            })
            continue
        a_km, b_km = KM[f_st], KM[t_st]
        a_t, b_t = minutes(f_t), minutes(t_t)
        published = {f_st: f_t, t_st: t_t}
        enter = a_t if f_st == entry_station else time_at(KM[entry_station], a_km, a_t, b_km, b_t)
        leave = b_t if t_st == exit_station else time_at(KM[exit_station], a_km, a_t, b_km, b_t)
        timing = "published" if (f_st == entry_station and t_st == exit_station) else "interpolated"
        local = len(number) == 5 and number[:2] in ("95", "96")
        key = (hhmm(enter), hhmm(leave))
        service = "SUBURBAN_EMU" if local else "MAIL_EXPRESS"
        same = next(
            (k for k, p in paths.items()
             if p["service"] == service and abs(p["_enter"] - enter) <= 1 and abs(p["_leave"] - leave) <= 1),
            None,
        )
        if same is not None:
            paths[same]["shares_path_with"].append(number)
            if days != "?":
                paths[same]["_unknown_days"] = False
            continue
        paths[key] = {
            "train_no": number,
            "name": name or ("EMU local" if local else ""),
            "direction": direction,
            "service": "SUBURBAN_EMU" if local else "MAIL_EXPRESS",
            f"{entry_station.lower()}_time": hhmm(enter),
            f"{exit_station.lower()}_time": hhmm(leave),
            "timing": timing,
            "published_times": published,
            "source": SOURCES[page],
            "days": "daily",
            "shares_path_with": [],
            "_unknown_days": days == "?",
            "_enter": enter,
            "_leave": leave,
        }
    out = []
    for p in sorted(paths.values(), key=lambda p: p[f"{entry_station.lower()}_time"]):
        all_unknown = p.pop("_unknown_days")
        p.pop("_enter"), p.pop("_leave")
        if all_unknown:
            p["days"] = "assumed_daily"
        out.append(p)
    return out, excluded


def main() -> None:
    dn, dn_ex = build_direction(DN_ROWS, "DN")
    up, up_ex = build_direction(UP_ROWS, "UP")
    for p in dn + up:
        # Order the time keys KYN, KJT in every entry.
        p["kyn_time"], p["kjt_time"] = p.pop("kyn_time"), p.pop("kjt_time")
    data = {
        "section_id": "KYN-KJT",
        "name": "Kalyan Jn - Karjat Jn (Central Railway, Mumbai division)",
        "corridor_id": "KYN-PUN",
        "from_station": {"code": "KYN", "name": "Kalyan Jn", "km": KM["KYN"]},
        "to_station": {"code": "KJT", "name": "Karjat Jn", "km": KM["KJT"]},
        "lines": ["UP", "DN"],
        "up_means": "towards Mumbai (KJT -> KYN); DN = away from Mumbai (KYN -> KJT)",
        "ohe_common": True,
        "ohe_common_note": (
            "Assumption, not from a published source: the UP and DN contact wires are treated as sharing "
            "OHE structures, so a power block (TRD/OHE work) needs both lines (line BOTH)."
        ),
        "source": {
            "publisher": "erail.in 'trains between stations' pages (public train timings)",
            "urls": sorted(set(SOURCES.values())),
            "retrieved": "2026-12-06",
            "as_of": "The pages show no 'as of' date; the date selector was set to 6 Dec 2026.",
            "method": (
                "Hand transcription of train number, name and published times, built into this file by "
                "tools/sections/build_kyn_kjt.py. Not a copy of the pages."
            ),
        },
        "approximations": [
            "Trains that stop at both KYN and KJT keep their published times there (timing 'published').",
            "Trains passing KYN or KJT without stopping get times there by linear interpolation on approximate "
            "chainage between the published stops around them (timing 'interpolated'); real passing times differ.",
            "Station chainage (km from CSMT) is approximate: " + ", ".join(f"{k} {v}" for k, v in KM.items()) + ".",
            "Listings of one service class with times at most 1 min apart are one path (the first listing's "
            "times are kept); the other train numbers are in shares_path_with. A path "
            "whose days of running could not be read is assumed to run every day (days 'assumed_daily').",
            "Left out: trains via Karjat-Panvel (Mumbai-side station Vasai Road or Panvel) and temporary specials "
            "(see excluded).",
            "Times are those of one listing day; the timetable changes over the year.",
            "No Vande Bharat, Rajdhani, Shatabdi or Duronto path over KYN-KJT appeared in the listings, so no "
            "train here is premium (priority 1).",
        ],
        "priority_classes": {
            "SUBURBAN_EMU": {"train_type": "PASSENGER", "operational_priority": 3, "disruption_penalty": 150.0},
            "MAIL_EXPRESS": {"train_type": "MAIL_EXPRESS", "operational_priority": 2, "disruption_penalty": 300.0},
        },
        "trains": dn + up,
        "excluded": dn_ex + up_ex,
    }
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    for d, rows in (("DN", dn), ("UP", up)):
        print(d, len(rows), "paths;", sum(r["service"] == "SUBURBAN_EMU" for r in rows), "locals;",
              sum(r["timing"] == "interpolated" for r in rows), "interpolated;",
              sum(r["days"] == "assumed_daily" for r in rows), "assumed daily")
    print("excluded", len(dn_ex) + len(up_ex))


if __name__ == "__main__":
    main()
