# Style guide: "Petrol and brass"

Use these colours in every Universal Transformer UI, including the future Spring Boot version.
They are defined as CSS variables at the top of `app/static/index.html` and `app/static/login.html`.

## Brand

| Role | Hex | Use |
|---|---|---|
| Petrol (navy) | `#0B2F35` | Top bar, login side panel |
| Petrol, raised | `#16454C` | Active tab, hover on the top bar |
| Teal (accent) | `#0E7C7B` | Primary buttons, links, focus |
| Teal, hover | `#0A5F5E` | Primary button hover |
| Teal, soft | `#E0F2F1` | Selected rows, "transformed" badge |
| Brass | `#D4A84B` | Logo word "Transformer", active-tab underline, avatar. Highlight only, never for buttons or status |
| Paper | `#F6F4EF` | Page background |
| Ink | `#1B2A2C` | Body text |
| Muted ink | `#5E6B6C` | Secondary text |
| Line | `#E2DDD2` | Borders and dividers |
| Code panel | `#0D2A2F` on text `#E3EFEE` | Payload viewers |

## Status (kept separate from the brand accent)

| Status | Text | Background |
|---|---|---|
| Delivered / success | `#1E6B34` | `#E3F1E6` |
| Transformed / info | `#0A5C5B` | `#E0F2F1` |
| Received / warning | `#8A5A00` | `#FBF0DC` |
| Failed / error | `#A3261C` | `#F9E3E1` |

## Rules

- One primary (teal) button per screen area; everything else is outlined.
- Brass is a highlight colour: use it sparingly and never to show a status.
- Red is only for errors and destructive actions (Delete, Disable).
- Text on a coloured background uses the dark shade of the same colour family.
