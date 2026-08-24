import json

with open("data/instrument_master.json") as f:
    data = json.load(f)

instruments = data["instruments"]

# Find a few real Nifty option entries to see their exact symbol format
count = 0
for item in instruments:
    if item.get("name") == "NIFTY" and item.get("instrumenttype") == "OPTIDX":
        print(item)
        count += 1
        if count >= 5:
            break