# OpsPilot — Design System (`DESIGN.md`)

## Visual Direction
Monochrome B2B operations workspace in Light Mode, designed for clarity, high-signal operational review, and zero visual clutter.

## Color Palette
| Token | Hex | Usage |
| :--- | :--- | :--- |
| Canvas | `#F8F9FA` | App background, right-hand details column, subtle trace containers |
| Surface | `#FFFFFF` | Primary cards, conversation column, agent reply bubbles |
| Surface Muted | `#F1F5F9` | Customer message bubbles, hover states |
| Border Soft | `#E4E4E7` | 1px structural dividers and card borders |
| Ink Primary | `#111111` | Primary actions (`Send`, `Approve Refund`), headings, key values |
| Ink Secondary | `#334155` | Supporting copy and expanded trace JSON |
| Ink Muted | `#64748B` | Secondary labels, timestamps, latency metrics |
| Amber (Guardrail/Pending) | `#FEF3C7` / `#B45309` | Used **only** for `Needs Approval` / `Pending` / guardrail escalation states |
| Green (Eligible/Approved) | `#DCFCE7` / `#15803D` | Used **only** for `Eligible` / `Approved` / `200 OK` states |

## Typography
- **UI Text**: `IBM Plex Sans` (`400`, `500`, `600`, `700`)
- **Technical Metadata**: `IBM Plex Mono` (`400`, `500`, `600`) for order IDs, prices, execution latency (`42ms`, `18ms`), and expanded trace JSON.
- **Numeric Alignment**: Always apply `font-variant-numeric: tabular-nums;` (`tabular-nums` in Tailwind) to prices, order IDs, and latency readouts.

## Layout & Telemetry Rules
- **3-Column Desktop Layout**: Slim 56px navigation rail + ~58% customer conversation column + ~36% order & approval details column.
- **No Raw JSON by Default**: Tool-call traces are hidden by default inside each Agent Activity row and revealed only when clicking the subtle `"Inspect trace"` toggle.
- **Consistent Latency**: Every Agent Activity row displays its execution latency in milliseconds on the right side.
