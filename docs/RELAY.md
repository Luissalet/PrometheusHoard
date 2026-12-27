# The relay: another Spark goes on

If the Spark where Faustus and Hermes live goes off and nobody can press its button, another one starts them with a copy a few seconds old. When the first one is back, it waits, and brings the work home with everything written meanwhile.

`relay_status`, `relay_install`, `relay_rehearse`, `relay_address`, `relay_move`, `relay_back`, `relay_uninstall`; `GET /api/relay`; the Copies tab of the watch page. The nightly copy and the notices are in [the house](HOUSE.md).

## What each Spark does

| Role | Which | What it does |
| --- | --- | --- |
| Home | The one where Faustus lives | Sends the live copy. Its services ask before they start |
| Next in line | The two with most room | Keep the copy and the programs. The first goes on; the second, if the first is off too or could not |
| Witness | The rest | Remembers who is in charge and says whether it sees home |

`post.py` runs on every Spark, started by cron, and needs nothing of Prometheus to be up. The posts read each other every five seconds on port 5297, by all their addresses. What they say there can only be read: nobody gives orders to anybody from outside.

## Who is in charge

A *term*: a number, a Spark and since when, in `term.json`. The highest number is the truth. It is written to the disk before anything starts.

| What happens | What is done |
| --- | --- |
| Home gives no sign (its post, its SSH, a ping) for ten minutes, on any network | The first in line asks. Another Spark that does not see home either says yes, and writes it down. Then it takes the next term, checks the databases and starts the apps |
| One Spark sees home and another does not | Nothing |
| A Spark sees nobody and has no way out to the internet | Nothing: the one cut off is itself |
| Home sees nobody and has no way out | It stops its apps after eight minutes, before anybody can go on, and starts them when somebody tells it that nobody did |
| Home starts after being off | Its services ask (`ExecCondition`). Off for less than eight minutes, or another Spark says that nobody went on: they start. Another one is in charge: they stay stopped. Nobody answers: they wait, a notice says so and opens a page with the button. Nothing else that arrives at that address counts as pressing it |
| The Spark that went on goes off too | Nobody else goes on: the last word is on its disk |
| Faustus is taken to the PC, or its services are disabled | The relay rests: nobody starts an old copy. It goes on by itself when they are back |
| Two Sparks went off one after the other | The next in line, with its own copy |

## What can be lost

What was written after the last copy, and only while home is off: it stays on its disk and is added when it comes back. The databases that matter are looked at every ten seconds and read when they changed, one second of reading for every twelve of rest; the others, one for every sixty.

`flow.py` reads a database as a power cut would leave it: the file and its journal at one instant. With a WAL it holds a read transaction while it reads; without one it checks that nothing moved, and after two tries asks for a read lock: its writers wait while that lasts, three seconds at most. It never writes on that side. Pieces of 64 KiB travel, only the ones that changed, and a batch is applied when all of it is on the disk, so a cut leaves the copy of before.

The programs, their packages and the browser (`rsync`) go every six hours and as soon as home has a new version.

## The Hub on a trip

While the Hub and its apps are on a trip in that Spark (`docs/travel.md` of the Hub), they go on too. Nothing has to be set: the copy takes in the data of `~/hoard-travel` from the moment `state.json` says that the trip is there, and stops when the PC has it back. The programs travel with the others.

On the Spark that goes on, Faustus and Hermes start first and do not depend on it; with less than 3 GB of memory left it waits. Then `travel_node.py adopt` raises the number of the trip and starts the Hub. That Spark may have no session of the user, so `hands/` answers there as `systemctl` and `tailscale`, and the post keeps the Hub up. Its addresses are the ones of that Spark, each app on its usual port. Home, when it is back, steps aside with `yield`, and takes the trip again together with Faustus. The PC brings back whichever copy has the highest number, wherever it is. While home waits, its own address leads to Faustus and Hermes only: the Hub is opened at the address of the notice.

A trip that is on its way back to the PC is not touched.

## Coming back

While something is handed over, the house is told to leave the apps alone: what is stopped on purpose is not a fall. Measured between two real Sparks with 19 GB, 290,000 files and 161 databases: 91 seconds to go on in the other one and 92 to come back, at the same address, with every row.

Home waits fifteen minutes up and five without anything being written, or for `relay_back`. Hermes watches shops and hardly ever stops writing, so after an hour up it only waits for Faustus not to be answering anybody. While it waits, what arrives at its address goes on to the Spark in charge, so the phone notices nothing.

1. It fetches the data while the other one keeps working.
2. The other one stops. Only what changed since then travels. Both ends compare a digest of every file.
3. What home had written after its last copy is added: rows and files the other one does not have. Where both touched the same row, the one that went on counts and it is said.
4. The folders change places; what there was stays beside as `data.antes-<date>`. The other one signs that it lets go, and home starts.

A cut before the signature leaves the other one in charge: it goes on by itself after fifteen minutes. If the apps do not answer at home, it takes them again. If home has gone off twice in a day it does not come back by itself.

## The phone

One notice: what happened, where it goes on, up to when it has everything and what is missing. The next one takes its place.

While home is off its address is off too. `relay_address` gives each Spark in line its own in the same private network, with no privileges and nothing installed in the system, and answers a link for each: the person opens it once and accepts (Copies, «Dirección para el móvil»; Before leaving says so while no Spark in line has one). From then on the notice opens that address, and the icon of Faustus on the phone goes there until home answers.

The private network also says, from outside the house, whether home is on: while it does, nobody goes on.

## Rehearsing

`relay_rehearse` starts the apps with the copy of that moment on the Spark that would go on, in a closed room with no network but its own loopback, and checks every database. Nothing real is touched. `relay_move` is the real thing, with both Sparks on and nothing to lose.
