# Friday Desktop — Sound Asset Attribution & Provenance

All bundled audio assets in `public/sfx/` and procedural WebAudio synthesizers in `src/lib/sfx.ts` are original or CC0-compatible assets produced specifically for **AOI / Friday Desktop**. No third-party copyrighted recordings or unverified sound packs are redistributed.

## Bundled Signature Audio Assets (`public/sfx/*.ogg`)

| Asset Filename | Mapped Event(s) | Origin / Creator | License | Attribution Required |
|---|---|---|---|---|
| `greeting_chime.ogg` | `prayer.time`, Greeting | AOI / Friday Audio Pipeline (Original) | Project Original (MIT/Proprietary to AOI) | No |
| `confirm_soft.ogg` | `mascot.dock`, Soft Confirmation | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `servo_gesture.ogg` | `mascot.detach` | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `happy_sparkle.ogg` | `mascot.happy` | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `thinking_pulse.ogg` | `mascot.thinking` | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `success_bloom.ogg` | `water.goal`, `focus.complete` | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `error_gentle.ogg` | `mascot.error` | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `excited_celebration.ogg` | Mascot Celebration | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `surprise_pop.ogg` | Mascot Surprise | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `confused_tilt.ogg` | Mascot Confused | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `annoyed_grumble.ogg` | Mascot Annoyed | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `bored_sigh.ogg` | Mascot Bored | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `sleepy_yawn_soft.ogg` | Mascot Sleepy | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `sleepy_zzz_drift.ogg` | Mascot Idle Sleep | AOI / Friday Audio Pipeline (Original) | Project Original | No |
| `shock_impact_soft.ogg` | Mascot Impact | AOI / Friday Audio Pipeline (Original) | Project Original | No |

## Procedural WebAudio Micro-SFX (`src/lib/sfx.ts`)

Zero-latency (`<2ms`) synthesized micro-interactions generated locally via Web Audio API (`AudioContext` sine/triangle envelopes with ±2% controlled pitch variation):
- `island.expand` / `island.collapse` / `island.tab_switch` / `island.pin` / `island.unpin`
- `water.intake` / `water.reminder` (resonant droplet blip)
- `prayer.upcoming` (calm fifth-interval chime)
- `todo.add` / `todo.complete` / `todo.delete`
- `focus.start`
- `media.track_change` (off by default)
