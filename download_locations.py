
import json
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "static" / "data"
OUTPUT_FILE = OUTPUT_DIR / "india_locations.ndjson"

URL = "https://api.openadmindata.org/api/v1/countries/in.json"


def main():
    try:
        print("Downloading India location data...")

        request = urllib.request.Request(
            URL,
            headers={"User-Agent": "ReSeek/1.0"}
        )

        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))

        # Extract hierarchy
        location_data = data["data"]
        states = location_data["state"]
        districts = location_data["district"]

        if not states or not districts:
            raise ValueError("State or district list is empty.")

        records = []

        for state in states:
            name = state.get("name_en", "")
            if not name:
                continue

            records.append({
                "level": 1,
                "name": {"en": name},
                "parent": None
            })

        for district in districts:
            name = district.get("name_en", "")
            parent = district.get("parent_name_en", "")

            if not name or not parent:
                continue

            records.append({
                "level": 2,
                "name": {"en": name},
                "parent": {
                    "name": {"en": parent}
                }
            })

        records.sort(
            key=lambda x: (
                x["level"],
                x["name"]["en"].lower()
            )
        )

        if not records:
            raise ValueError("No valid records found.")

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        with OUTPUT_FILE.open("w", encoding="utf-8") as file:
            for record in records:
                file.write(
                    json.dumps(record, ensure_ascii=False) + "\n"
                )

        print("\nSUCCESS!")
        print("States / UTs:", len(states))
        print("Districts:", len(districts))
        print("Saved:", OUTPUT_FILE)

    except Exception as error:
        print("\nFAILED:", repr(error))

        if isinstance(error, KeyError):
            print("Unexpected response keys. Check the API response structure.")


if __name__ == "__main__":
    main()
