# The house: the Sparks with nobody around

Prometheus looks after the Sparks, the model and the services of the family that live on them. It asks for real, puts right what it can, writes down what it did, and calls a person only when one is needed.

## What it watches and what it does

| What | How it knows | What it does before calling |
| --- | --- | --- |
| Services (units marked `(Hoard Hub placement)`, and the Hub on a trip) | `GET /api/health` on the port they really listen on (of several, the one that says it is the app), every minute; their page and `/api/ready` every ten | A service that is up and does not answer three times in a row is restarted: now, after 5 and after 15 minutes. One that falls again and again rests before the next start. What `systemd` is already restarting is left to it; one stopped in order has 20 minutes of courtesy; one that is disabled is not watched |
| The model | A sum, different every time, every 10 minutes. One good answer settles it; bad needs three in a row. A silent server whose counters move is busy, not hung | Loads the recipe again: now, after 15 and after 45 minutes. Never while the Sparks are a workshop, or after somebody unloaded it. With a Hub around, only if nobody holds the model |
| The way to the model | After each good answer, the same question through [the model queue](QUEUE.md), which everybody uses | Restarts the queue; if its thread is blocked or it goes on, the whole app by its service |
| A power cut | A new boot that nobody ordered; two Sparks in the same quarter of an hour is the power | Waits for all of them, wakes the ones that are off, loads the model and asks it something |
| Heat | See *The brake* | Clocks down, then a pause of the heavy work; if the model alone is too much, it rests until the Spark is cool |
| Disk | Free space, free files and the pace of the last three days | Deletes what comes back by itself: image builds, unnamed images, old logs, package caches |
| Memory | Less than 1.2 GB available | Sends cold pages of the services to swap; nothing stops |
| Internet and the private address | Router, names, internet and Tailscale, each on its own; every published door opened with its certificate | Nothing for the internet; restarts the private network; publishes again a door that has gone |
| The PC (when `house_pc_url` is set) | Its remote control is asked every minute through the private network, as the person would come in; every ten, for a picture of its screen turned into video and for the live line. When it does not answer: is the machine on the private network? is this Spark on it? | Wakes it when it has a cable: now, after 4, 15 and 60 minutes. What fails inside the PC is mended by its own watch |
| What expires | The key of the Spark and of the phones, the certificates | Tells 30, 14 and 7 days before |

## The page

`/vigilancia` on Prometheus, light enough for a phone with bad coverage. How everything is and what happened, what has to be true before leaving, the copies with a button to go back to each one, and the settings. A notice opens it at the button it carries. Any page of the family can hold it: `import { mount } from "/house/ui.js"`. The same is in the `house_*` tools and in `GET /api/house` and `GET /api/house/ready`.

## The PC

Somebody handles the PC of the house from far away with Tesla's Hoard, and nobody is at home to press its button. `house/pc.py` tells three things apart: there is a way in; the PC is on and lets nobody in; it is off, asleep or without a network. When it is this Spark that has no network, nothing is said.

- The phone is told after five or six minutes, always and directly: the Hub that carries the other notices lives on that very PC.
- **Orders.** The watch of the PC comes every minute to `POST /api/house/pc`, says how it is, and takes the order that waits: start its remote control again (`hand`, `page`), its private network (`tailscale`) or Windows (`restart`). They are signed with a key the PC gave, last ten minutes, and are obeyed once. They work when nothing else of the PC answers.
- **Waking it** needs a network cable on the PC and that the packet reaches its network. When the Sparks are behind a switch of their own, `house_pc_wake_to` adds the address that crosses it.
- `house_pc` reads it and sets the address; `house_pc_order` gives the orders. The page has a line for it with its buttons, and the list before leaving four more rows.

## Calling

With the Hub of the PC around, notices go through it as always. Without it for two hours, or on a trip, they go straight to the phone, with the subscription the phone gave to Faustus: Faustus itself may be what is down. A notice says what happened and what to do and carries the button for it. When the trouble goes away by itself, the notice on the phone changes in silence. Without internet it waits.

Away, one line a day: `Todo bien: el modelo contesta en 0,4 s y la copia de esta noche se puede restaurar.` or what happened and was put right.

When the Hub is back, it hears on the bus what happened meanwhile (`prometheus.house.happened`, with one `id` for each thing: once when it needs a person, once when it is over), so the monitor of the family keeps the incidents of the days without the PC.

## The copy

Every night the data of each app goes to another Spark, in pieces named by their SHA-256: only what changed travels. Databases are copied with SQLite's online copy, so the app keeps working; one that its program never lets go of, as in a browser's profile, goes as it is after twenty seconds. A copy counts after its proof: every database is rebuilt on the other Spark, opened, checked and counted against the original, and every new piece is read back. Seven nights are kept, and besides them the last one with nothing damaged.

`house_restore` rebuilds and checks the data first, stops the app, changes the folders and starts it; if it does not answer, everything goes back. What there was stays beside it as `data.antes-<date>`. `house_boot_copy` starts the app itself with a copy, with no network but its own loopback: in a network namespace or, where the system does not let a user make one, in an empty container that sees the programs of the Spark read only.

## The programs on each Spark

`house_install` leaves them in `~/.local/share/prometheus-house` and starts them with cron; `house_uninstall` takes them out.

**The brake** (`house/cool.py`). A Spark that asks for too much power or gets too hot switches off at once, leaves nothing in its log and may not wake over the network. Two things keep it on, and both live inside the machine. A ceiling on the GPU clock, always: the one a service of that Spark sets at boot, else `house_gpu_cap`, else `workshop_gpu_mhz` (2200). And below it, steps: it reads the board every 2 seconds, looks where it will be in 15, and from 92 °C on the board or 84 °C on the GPU lowers the clocks of the GPU (2000, 1700, 1300, 900 MHz) and of the processor (85 to 40 %). In the last step it pauses the heavy work of the workshop folder, which goes on when it cools; while the guard of the [workshop](WORKSHOP.md) is there, pausing is left to it. It never touches the model nor the services, and climbs back slowly. The clocks need `sudo -n`. `house_brake: false` in the settings and `house_install` again take it out and leave the lookouts.

**The lookouts** (`house/lookout.py`). The one beside Prometheus restarts it when it stops giving signs of life. The ones on two other Sparks look for its Spark by all its addresses; if none answers and their own network works, they wake it at 2, 5 and 10 minutes and tell the phone at 30. If there is a program called `relevo` in that folder they call it instead (`relevo off|back`, with the facts as JSON on its input) and, when it answers 0, leave the telling to it. That program is [the relay](RELAY.md).

## Working on the machines

`house_hold` with some minutes before an update or before stopping something by hand: nothing is repaired nor told until then. Closing Prometheus gives the lookouts 20 minutes of courtesy.
