# Demo Prep Checklist

Customize a `data/businesses/template-*.json` into a real BusinessProfile when a
cold-outreach lead replies with interest. Target: ~30 seconds from "they
replied" to "ready to demo".

## When to use

A reply to one of the 14 cold emails (or any future outreach) is the trigger.
The reply lead's category determines which template to copy.

Coverage of current templates:

| Category | Template | Notes |
|---|---|---|
| Water damage restoration | `template-water-damage.json` | 24/7 emergency, insurance-driven |
| HVAC contractor | `template-hvac.json` | 24/7 emergency in peak season |
| Electrician | `template-electrician.json` | ESA-licensed; no 24/7 by default |
| Locksmith | `template-locksmith.json` | 24/7 emergency, lockout-heavy |
| Appliance repair | `template-appliance-repair.json` | No emergency line |

Pest control is not templated (only 1 of 18 leads, low priority).

## 30-second customization recipe

1. Copy the matching template:

   ```powershell
   Copy-Item data/businesses/template-<category>.json data/businesses/<lead-slug>.json
   ```

   Where `<lead-slug>` is a short kebab-case id derived from the lead's name
   (e.g. `acme-water-damage`, `northside-electrical`). Must be filesystem-safe
   and match the `id` field inside the JSON.

2. Open the new file and change exactly four things (in this order):

   - `id` → the same `<lead-slug>` as the filename stem
   - `name` → the real business name from `leads.db`
   - `phone` → the lead's actual phone from `leads.db`
   - `persona_notes` → drop the `TEMPLATE — …` preamble and replace with
     1-3 sentences pulled from your conversation/research with the lead

3. Optional polish if the reply gave you enough to work with:

   - Trim or extend `services[]` to match what the business actually does
   - Adjust hours if the lead mentioned different ones
   - Set `emergency_24_7` based on whether they actually run an after-hours line
   - Narrow `service_area` if they only cover specific neighborhoods

4. Validate it parses before the demo:

   ```powershell
   .venv/Scripts/python.exe -c "from trades_agency.receptionist.config import load_profile; p = load_profile('<lead-slug>'); print('OK:', p.name)"
   ```

   If you see `OK: <Business Name>`, you're ready.

5. Launch the receptionist with the new profile (command depends on which
   entry point you're using for the live demo — check
   `src/trades_agency/receptionist/` for the current run script).

## Where lead data lives

Pull `name`, `phone`, `category`, and any review-derived signal from `leads.db`:

```powershell
.venv/Scripts/python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
cur = conn.cursor()
cur.execute(\"SELECT name, phone, category, rating, review_count FROM leads WHERE place_id = ?\", ('<their place_id>',))
print(cur.fetchone())
"
```

Their `place_id` is in any reply log row, send row, or `outreach stats` output.

## Things to remember

- **Templates have placeholder phones** (`+1 416 555 01xx`). NEVER demo without
  replacing the phone — a live demo using a 555 number breaks trust.
- **`escalation_phone` should be the owner's real cell** if they want overflow
  routing. If you don't have it, drop the field — the receptionist handles
  null gracefully.
- **Pricing in templates is realistic but not theirs.** Confirm at least the
  service-call / diagnostic fee with the lead before quoting it on a demo
  call. Wrong pricing is a credibility killer.
- **Persona notes are the highest-leverage field.** A generic profile sounds
  generic. 2-3 specific sentences ("Family-owned since 1992", "We work mostly
  with property managers in North York", "Crews are ESA-licensed") make the
  receptionist sound like it actually works there.
