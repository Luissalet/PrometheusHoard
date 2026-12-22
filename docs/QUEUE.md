# The model queue

One address in front of the language model for everything that uses it: Faustus, the Hub, the apps, the agents and any OpenAI-compatible client.
It listens on port 8887 (`queue_port`) next to the server's own, and `GET /api/endpoints` gives that address as the `base_url` of the default chat
model (`direct_url` is the server itself), so nobody has to be told about it. It lives inside Prometheus, on its own thread. If it is not up, the
catalogue gives the server's address and everything works without it.

## Who goes first

| Class | What it is | How it is treated |
| --- | --- | --- |
| `person` | somebody asked and is looking | goes in now |
| `sight` | a page needs it to be drawn | goes in beside the person, a few at a time |
| `due` | work with a time | before the rest; as something on screen when its time gets close |
| `back` | background work | steps aside while a person is answered |
| `night` | the night turn | last by day; at night it has the machine |

`person` needs a turn opened by a real gesture: its id says when, it lasts fifteen minutes, serves three calls at once and cannot be opened more than
six times a minute. Anything else that says `person` is served as `sight`, and the answer says why (`X-Hoard-Why`).

When a person comes in, background answers are cut in the server: what was still being read is read again later from the server's own cache, and what
was being thought or written goes on **from the same word** (`continue_final_message`), so nothing is lost. Answers with tools or a fixed format that
have already begun to be written are left to finish. Three seconds after the person's last call the rest goes on; with somebody around, three at once;
with nobody for five minutes, twelve. Something that has waited ten minutes behind a person gets one place.

## Saying what a call is for

Headers, or the same names in a `hoard` object of the body (it never reaches the server): `X-Hoard-App`, `X-Hoard-For` (`task`: a short fixed name of
the function), `X-Hoard-Class` (`need`), `X-Hoard-Turn` (`turn`), `X-Hoard-Due` (`due`), `X-Hoard-Work` (`work`), `X-Hoard-Fresh` (`fresh`),
`X-Hoard-Ticket` (`ticket`), `X-Hoard-Wait` (`wait`: seconds it waits while the model is away).

While a streamed call waits it receives SSE comments, which clients skip:
`: hoard {"state":"waiting","place":3,"eta_s":40,"es":"Tercero, 40 s","en":"Third, 40 s"}`.

Two requests that say the same at the same time share one answer. One that is repeated is answered from memory (a week at temperature 0, six hours
otherwise), except to a person or to whoever has just had it: they want another one. `fresh` and `seed` always get their own.

## When the model is away

`person` and `sight` are told at once (503 `model_away`, with `back_at` and `Retry-After`, spread out). The rest wait in the queue, also with half an
answer written, and go in one by one when the model is back. The workshop is told who asked for it.

Unloaded with a time to come back that is later than something can wait (an hour for the background, six for the night), or with no time at all (five minutes), it is told instead of being kept hanging. A background call that never said it could wait (`need`, `due`) is told at once, unless the model is about to be there (two minutes): its app may have another way of doing it. One with part of its answer written waits like the rest. `X-Hoard-Wait` says otherwise for one call.

With nothing loaded the door goes on being there: `GET /api/endpoints` gives it in `queue` (`base_url`, `models`, `recipe`, `ready`, `why`, `back_at`), so whoever reads the list still has where to go, and hears until when.

## Reading and changing it

On the queue's port: `GET /hoard/queue`, `/hoard/spend?days=`, `/hoard/recent`, `/hoard/waits`, `/hoard/place?ticket=`; `POST /hoard/cancel {ticket, mine}` (`mine`: only for whoever asked with that ticket, when two share the answer),
`/hoard/pace {app, task?, pace}`, `/hoard/served {work, kept, discarded}`, `/hoard/turns {app, how, id?}`. In this app: `/api/model/queue`, `/api/model/spend`,
`/api/model/recent` and `POST /api/model/{cancel,pace,served}`. Tools: `model_queue`, `model_spend`, `model_pace`, `model_cancel`, `model_served`.

Paces: `normal`, `slow` (one at a time, with rests), `night` (only at night with nobody around), `off` (told at once with 429).
The accounts are in `<data>/modelq.sqlite3`: figures only, never the text of a call. Machine time is shared out among the answers written at once.

## Measuring

`python scripts/queue_bench.py --url http://HOST:8887/v1 --direct http://HOST:8888/v1` measures how many at once the server takes well, what a person waits
with and without the queue, and that cancelling frees the server; it prints the `queue_limits` that come out of it. `--sim` does it against a pretend
server with the published times of DeepSeek V4.1 Flash on four Sparks (the ones the defaults come from):

| A person asks (400 tokens) | first word | tokens/s | done |
| --- | ---: | ---: | ---: |
| alone | 0.4 s | 67 | 6.4 s |
| with six background answers, no queue | 0.4 s | 25 | 16.3 s |
| with six background answers, queue | 0.4 s | 66 | 6.5 s |
| while 60,000 tokens are being read, no queue | 11.3 s | 63 | 17.6 s |
| while 60,000 tokens are being read, queue | 0.6 s | 66 | 6.6 s |

Limits: only vLLM and SGLang can go on with a half-written answer; with other servers an answer is only stopped before its first word. Requests sent straight to
the server's own port are not ordered, only counted (`outside`).
