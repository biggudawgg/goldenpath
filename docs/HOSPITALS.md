# Hospitals: what the vehicle page shows and how to verify it

The vehicle page lists hospitals by predicted travel time and shows what each one offers. Every fact has a status:

- **Verified**: a person checked it. The page shows who, how and when.
- **Unverified**: it comes from an OpenStreetMap tag, which anyone can edit.
- **Not checked**: nobody knows yet.

Free beds, ICU beds and doctors on duty are not shown. No public live source exists, and stale numbers could send an ambulance to a full hospital.

## Sources

| Fact | Automatic source | Status without a person |
|---|---|---|
| Name, location, address, website | OpenStreetMap (`data/hospitals_osm.json`, cached, gitignored) | unverified |
| 24x7 emergency | OSM `emergency=yes/no` (about 1 in 10 hospitals tagged) | unverified |
| Trauma, burns | OSM `healthcare:speciality` (almost never tagged in Bengaluru) | unverified |
| Cath lab, stroke-ready, children's emergency, maternity emergency | none: OSM "cardiology" or "paediatrics" doesn't mean these | not checked |
| PM-JAY | none: the official search sits behind a CAPTCHA, so check it by hand | not checked |
| Emergency entrance | OSM `emergency=emergency_ward_entrance` (2 in the city) | unverified |
| Phone | OSM `phone` | unverified |

People-checked facts live in `data/hospitals_verified.json`, which is in git. The prediction service re-reads it when it changes, with no restart.

## Recording a check

```powershell
.venv\Scripts\python.exe -m goldenpath.hospitals find "st john"
.venv\Scripts\python.exe -m goldenpath.hospitals verify way-123 trauma yes --source "phone call to the ER desk" --by asha
.venv\Scripts\python.exe -m goldenpath.hospitals verify way-123 pmjay yes --source "hospitals.pmjay.gov.in search" --by asha
.venv\Scripts\python.exe -m goldenpath.hospitals entrance way-123 12.93012 77.61935 --source "site visit" --by asha
.venv\Scripts\python.exe -m goldenpath.hospitals phone way-123 "+91 80 2206 5000" --source "called the ER" --by asha
```

Facilities: `emergency`, `trauma`, `cardiac`, `stroke`, `burns`, `paediatric`, `maternity`. Schemes: `pmjay`. The answer `no` is worth recording too: it stops crews from going there for that condition.

What counts as a check: a call to the hospital's emergency desk, a visit, or an official list. A hospital's own marketing page is weaker. Say so in `--source`. Re-check yearly; the page shows the date.

The entrance matters most. Routes and ETAs go to the verified emergency entrance when there is one, not to the building's middle.

## Patient: voice description to hospital suggestions

The Patient button opens automatically after "Arrived" at a pickup. The crew says or types what they see. In English, Hindi or Kannada, the browser turns speech into text; Chrome sends the audio to Google to do this. Keyword rules on the phone (`responder/src/triage.ts`) then pick out conditions:

| Condition | Facility needed |
|---|---|
| Heart attack / chest pain | Cath lab |
| Stroke | Stroke-ready |
| Injury / accident | Trauma unit |
| Burns | Burns unit |
| Pregnancy / labour | Maternity emergency |
| Child (also any age under 14) | Children's emergency |

The rules skip negations ("no chest pain", "सीने में दर्द नहीं") and words inside other words ("stable", "heartburn"). The crew can tap to correct any condition.

GoldenPath then always offers two choices, from the 100 hospitals nearest by travel time:

- **Closest emergency department:** the fastest hospital with an emergency department listed.
- **Best equipped:** the hospital with the strongest evidence for every needed facility, fastest first among equals.

The evidence, from strongest to weakest:

| Evidence | Badge |
|---|---|
| Verified by a person | ✓ |
| Listed on OpenStreetMap | ? |
| A related speciality listed (e.g. cardiology for a cath lab, neurology or neurosurgery for stroke, orthopaedics for trauma, paediatrics for children, obstetrics or gynaecology for maternity, plastic surgery for burns) | ~ |

A hospital verified *not* to have a needed facility is never suggested. When either option rests on anything short of verification, it says "Not confirmed by a person: call ahead". If nothing fits, it says so and advises the closest. These are suggestions; the crew decides.

The conditions the suggestions were made for go with the hospital trip, shown on the trip card. They stay in memory and are cleared when the crew arrives at the hospital.

What was said stays in memory on the phone. It is never stored or sent. Only the needed facilities go to the server.

The Hindi and Kannada words in `triage.ts` need review by native speakers. With few facilities verified, "best match" will mostly say none is listed. That is honest, and the fix is verifying hospitals (above).
