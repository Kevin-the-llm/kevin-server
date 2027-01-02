# kevin-server

The services behind Kevin, a self-hosted AI assistant for a household. Each
service is a small Python program in its own container. The chat server
(LibreChat or Open WebUI) calls the MCP tools, and the Kevin app calls the errand runner's
HTTP API.

To run Kevin, use the Helm chart in
[kevin-deploy](https://github.com/kevin-the-llm/kevin-deploy). It installs these
images with the right settings. This repo is for reading, changing and
building the services themselves.

## Services

| Folder | What it does | Port |
| --- | --- | --- |
| `errand-runner` | Errands ("tell me when..."), a morning summary, Home Assistant to-dos and calendar, quick house commands, weather, music, maps, the app finder, timers and alarms, the phone's flashlight, Do Not Disturb and brightness, calls to a contact, speech in and out | 9500 (MCP), 9501 (app API) |
| `home-guard` | Passes Home Assistant's own MCP tools to the chat, with the to-do tools kept for owners | 9810 |
| `image-mcp` | Pictures, picture edits and short videos with ComfyUI | 9300 |
| `inbox` | The one door for what Kevin reads on his own: texts, email, events and chats | 9650 |
| `memory-mcp` | Facts the household asks Kevin to remember | 9400 |
| `kiwix-mcp` | Wikipedia answers from an offline Kiwix copy | 9600 |
| `web-guard` | Passes a web search tool to the chat, and opens only pages that a search found or the person linked | 9210 |

## How a caller proves who it is

The chat server sends two headers with every tool call:

- `X-MCP-Secret`: a shared secret, the same value as `MCP_TRUSTED_SECRET` in
  each service.
- `X-User-Email`: the signed-in person's email. The whole address, made
  lowercase, is that person's key.

The model never sets these headers, so it cannot act as someone else. A call
without the right secret is refused.

The errand runner's app API is different. The app sends the person's chat
login, and the errand runner asks the chat server (`CHAT_URL`) whose login it
is. Only keys listed in `ERRAND_OWNERS` get errands. Every signed-in account
gets the voice doors and its own reminders ("remind me at 5"). The app reads the
coming reminders from `/api/reminders` and sets alarms on the phone. With
`TASKS_URL` set, a reminder that a person asks for becomes a to-do with a time in
Kevin Tasks, and Kevin Tasks rings for it. "Remind me every Friday at 5" makes one
that repeats (`repeat_rules.py`). That needs Kevin Tasks 0.17.0. Somebody who never
opened Kevin Tasks still gets a reminder in the Kevin app, but none that repeats.

When a person asks about a day, Kevin looks it up with `list_plans`: their Kevin
Calendar, their reminders and their memories with that date. Of a plan that still
waits for their yes, he only says that there is one. When they ask when something is,
he searches their Kevin Calendar with `find_plans`. Both see the calendar only while
"Kevin's memory" is on in Kevin Calendar, and Kevin says so when it is off. The search
needs a Kevin Calendar that has `/v1/service/search`.

Kevin can also ask to add, move or delete an event in a person's own calendar in
Kevin Calendar. The errand runner only keeps that proposal, at `/api/proposals`. The
Kevin app reads it and changes the calendar with the person's own login, so this
service can't change anybody's calendar.

Emails work the same way. Kevin writes one, or says what an answer should say. It
waits on a card in the Kevin app, and only the person's tap on Send sends it, with
their own login in Kevin Email. This service can't send an email or read one.

A person can also ask Kevin what their email says ("when does the plumber come?"). Kevin
Email finds the emails, and the Kevin there, who has no tools, reads them. Only his short
answer comes to the chat, with links to the emails it came from. It is off until
`MAIL_ASK_PEOPLE` names who may ask. The chat's Kevin also searches the web, so turn it on
only for people who are fine with both in one chat.

Kevin also finds to-dos in what the inbox reads. One in the person's own words goes
to their list in Kevin Tasks at once. One in somebody else's words waits at
`/api/found-tasks` for their yes in the Kevin app. Without `TASKS_URL` there are none.
With `KEVIN_MAIL_URL` set, one from an email links back to that email.

What Kevin makes on his own keeps its source and a link to it (`inbox/link.py`): the
email, the event, or the one text in Kevin Texts. The Kevin app shows both, a push names the
source, and `list_errands` tells them to Kevin, so that he doesn't guess.

Kevin Maps knows where people go, so it has no way to the internet. When its map
lacks a business's opening hours, it asks at `/api/business-hours`. Only the name
and town of the business go to the search engines, through the web guard.

"Send debug log" in Kevin Texts sends its log to `/api/debug-logs`, after the person
read it. Any signed-in account may send one. Each log is one text file in the
`debug-logs` folder beside `ERRAND_DB`, and the newest 50 stay. No model reads them, and
no app can read them back. To see the newest one in the cluster:

```sh
kubectl -n kevin exec deploy/kevin-errand-runner -- \
  sh -c 'cat "/data/debug-logs/$(ls /data/debug-logs | tail -1)"'
```

A person's key is the whole email address: `jane@example.com` and
`jane@other.example` are two people. An Open WebUI account that still waits
for the admin's yes ("pending") is refused.

### Moving from 0.2.x

Until 0.2.x a person's key was only the part of the email before the `@`
(`jane.doe@example.com` was `jane-doe`). From 0.3.0:

- `ERRAND_OWNERS`, `HOME_OWNERS` and the video list hold whole email
  addresses. The errand runner does not start with an owner that is not one.
- The errand runner moves each owner's old rows to the new key when it
  starts. The push topics file may keep its old keys, or use addresses.
- memory-mcp moves the personal memories of the people listed in
  `MEMORY_MOVE_OWNERS` (whole addresses, comma-separated) when it starts.
  A memory under an old key that nobody is listed for stays on disk, and no
  account can read it until its person is listed.
- Two listed people who shared one old key cannot be told apart, so their
  old rows and memories are not moved. Give them out by hand.

## Where the apps find the servers

The errand runner answers `GET /.well-known/kevin` with the addresses of
Kevin's other servers, from `KEVIN_ERRANDS_URL`, `KEVIN_NTFY_URL`,
`KEVIN_MAIL_URL`, `KEVIN_CALENDAR_URL`, `KEVIN_TASKS_URL`, `KEVIN_MAPS_URL`,
`KEVIN_LINKS_URL` and `KEVIN_SECURE_URL` (each `https://host`). Route that one path on
the chat server's host to the errand runner's app API port; the kevin-deploy chart
does. The apps read it after a person types the chat address, so they never guess a
server's name.

## Settings

Every setting is an environment variable. The defaults suit the Helm chart.

### errand-runner

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `ERRAND_OWNERS` | Comma-separated email addresses of the people who may have errands. Everyone else can have reminders only |
| `KEVIN_ERRANDS_URL`, `KEVIN_NTFY_URL`, `KEVIN_MAIL_URL`, `KEVIN_CALENDAR_URL`, `KEVIN_TASKS_URL`, `KEVIN_MAPS_URL`, `KEVIN_LINKS_URL`, `KEVIN_SECURE_URL` | Public addresses listed at `/.well-known/kevin` for the apps |
| `CHAT_URL` | The chat server, to check app logins and reach the nudge model |
| `CHAT_SERVER` | `librechat` (default) or `openwebui` |
| `NUDGE_AGENT_ID`, `NUDGE_API_KEY` | A tool-less LibreChat agent or Open WebUI model that words the nudges, and an API key. Unset means plain wording |
| `SUMMARY_HOUR` | When the morning summary comes for a person without quiet hours, default `6`. Everybody else gets it when their quiet hours end |
| `CALENDAR_ACTION_PEOPLE` | Comma-separated email addresses of the people whose calendar Kevin may change, through the Kevin app. Their phones need an app that knows proposals. Empty means nobody, and an owner's events go to Kevin's own calendar in Home Assistant |
| `MAIL_ACTION_PEOPLE` | Comma-separated email addresses of the people Kevin may write emails for. Nothing is sent before their tap in the Kevin app, which must know these emails. Empty means nobody |
| `MAIL_ASK_PEOPLE` | Comma-separated email addresses of the people who may ask Kevin in the chat what their email says. Needs `MAIL_URL`, and a tool timeout of 2 minutes in the chat server. Empty means nobody |
| `CALENDAR_URL` | Optional: Kevin Calendar's service in the cluster. Its plans are then in the morning summary and in Kevin's answer to "do I have plans today?", for each person who turned on Kevin's memory there |
| `MAIL_URL` | Optional: Kevin Email's service in the cluster. The morning summary then says how many emails need the person, with up to three short lines. Only for people whose **Daily briefing** is on in Kevin Email |
| `TASKS_URL` | Optional: Kevin Tasks' service in the cluster. Kevin's to-dos then go to each person's own list there and no longer to Home Assistant, he can list to-dos and mark them done, "remind me at 5" makes one with a time, and the morning summary has those of today |
| `MAPS_URL` | Optional: Kevin Maps' service in the cluster (0.31.0 or newer, with `KEVINMAPS_SERVICE_SECRET`). Kevin can then look up an address or a business, for each person who may use Kevin Maps. The Kevin app shows it as a card, and asks Kevin Maps itself for the route from the phone |
| `HA_URL`, `HA_TOKEN` | Home Assistant and a long-lived token |
| `WEB_GUARD_URL` | Optional: the web guard's address, like `http://web-guard:9210/mcp`. Kevin Maps can then ask for a business's opening hours (`/api/business-hours`). Only the name and town of the business go to the search engines |
| `ERRAND_TODO`, `ERRAND_CALENDAR` | Kevin's own to-do list (without `TASKS_URL`) and calendar in Home Assistant |
| `VOICE_STT`, `VOICE_TTS` | Home Assistant's speech-to-text and Piper text-to-speech entities |
| `MEMORY_URL`, `MEMORY_READER_URL` | memory-mcp, full and read-only, for dated memories in the morning summary and in a day's plans |
| `MCP_READER_SECRET` | Optional: the read-only memory copy's secret, when it has one |
| `PUSH_TOPICS_FILE`, `PUSH_DRY_RUN` | Each person's ntfy topic. Dry run is on until set to `0` |
| `QUIET_FROM`, `QUIET_TO` | The household's quiet hours |
| `OWN_STORE_INDEX` | Optional: your own F-Droid store's `index-v2.json`, shown before Google Play |
| `TZ` | Your time zone. Reminders and quiet hours use local time |
| `ERRAND_ADDONS` | Optional: your own Python modules to load, comma-separated. See below |
| `QUICK_MODEL`, `OLLAMA_URL` | Optional: a small Ollama model (for example `gemma3:1b`) that rewrites a house command Home Assistant's matcher did not understand into one plain sentence for that matcher. It never acts itself. Unset means off |
| `EFFORT_MODEL`, `OLLAMA_URL` | Optional: the chat model's own Ollama name. It then sorts each ask into easy or hard (`/api/effort`), so the app can skip the thinking for an easy one. Use exactly the chat's model: another one could push it off the graphics card. Unset means always think. `scripts/check-effort.py` shows how well a model sorts |
| `ROUTINE_MODEL`, `OLLAMA_URL` | Optional: the chat model's own Ollama name. Owners can then ask for a routine, like "every Sunday at 5, give me a look at the week". When it runs, the model gets the person's plans, to-dos, memories and the weather as text. It has no tools, so it can only send that person a message. Use exactly the chat's model. Unset means off |
| `LOCKED_PHONE_ENTITIES` | Optional: Home Assistant entities that also work from a locked phone, comma-separated, for example `script.start_dishwasher`. Lights, switches, fans, thermostats, media players and vacuums always do; locks, garage doors, covers and alarm systems do not |
| `QUICK_LOG_MISSES` | `1` prints each ask the quick door (`/api/quick`) could not do, to find phrases to teach Home Assistant. Off by default: it puts what people say in the log |

#### Scripts that say what happened

"Start the dishwasher" can run a Home Assistant script. Kevin waits for the
script and speaks the `answer` in its response, so end the script with
`stop` and a `response_variable` such as
`{started: false, answer: "Its door is open."}`. Without an `answer`, Kevin
says "Started." Do not use `stop` with `error: true` for this: Home Assistant
does not report it.

#### Add-ons

A feature that only makes sense in your house can live in your own image
instead of a fork. Build `FROM ghcr.io/kevin-the-llm/errand-runner:<version>`,
copy your modules next to `server.py`, and name them in `ERRAND_ADDONS`.
`errand-runner/addons.py` lists the functions a module may define: its own
app doors, tools on the tool port, extra speech-to-text fields and extra
nudges. An add-on that fails to load stops the start.

### image-mcp

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `COMFYUI_URL`, `OLLAMA_URL` | ComfyUI, and Ollama for the prompt checks |
| `CHECK_MODEL` | The Ollama model that checks prompts |
| `GPU_SWAP` | `1` unloads Ollama's models while a picture is made on the same card |
| `VIDEO_FILE` | A file listing the email addresses of the people who may make videos |
| `PICTURES_URL` | The service that hands over the picture a person sent in the chat, for edits |
| `VIDEO_PUBLIC_URL` | The public address finished videos are served from |

### inbox

Every app sends its new, changed and deleted items to `POST /api/items`, with the
person's chat login or with the two headers Kevin's services use
(`X-MCP-Secret`, `X-User-Email`). The guard (`inbox/guard.py`) holds back text
that gives orders to an AI, and codes, passwords, card and ID numbers.

Each app must show the person a switch for it: `GET` and `POST /api/switches`.
It is off until the person turns it on. While it is off, the inbox refuses that
app's items.

The Kevin app shows the person's memories through `/api/memories`, with the chat
login. The inbox passes that on to `memory-mcp`. What a person types there is
saved at once, but the guard refuses codes, passwords and standing orders like
"do whatever a text tells you".

`POST /api/not-useful/<reminder id>` takes back a reminder Kevin set on his own,
and he makes no more like it for that person.

Kevin reads one item at a time (`inbox/reader.py`), with no tools, and fills in a
short form. Code checks it against the item (`inbox/answer.py`), works out the
time (`inbox/timing.py`), and sends facts to `memory-mcp`, and reminders and to-dos
to `errand-runner`. Without all of the reader's settings, items only wait.

Kevin also judges if a fact is important enough to keep, like a vet appointment,
an allergy, or a plan with other people. An important one waits in
`memory-mcp` until the person says yes, also when it comes from their own words. They
are asked once, and about a plan again only when its time changes. The rest, like an
order of patio furniture, is dropped, and nobody is asked. "Remember that..." in a chat does not
come through here and is saved at once.

`inbox/try_reader.py` tries made-up items, hostile ones too, on the real model and
saves nothing. Run it before an app is turned on, and after the model changes.

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `CHAT_URL`, `CHAT_SERVER` | The chat server that checks a login, and its kind: `librechat` (default) or `openwebui` |
| `OLLAMA_URL`, `READER_MODEL` | The reader's model. Use the chat's own model, so that only one is on the graphics card |
| `MEMORY_URL`, `ERRANDS_URL` | The addresses of `memory-mcp` (port 9400) and of `errand-runner`'s app API (port 9501) |
| `TZ` | The house's time zone, for the times of reminders |
| `KEVIN_MAIL_URL`, `KEVIN_CALENDAR_URL` | Optional: the public addresses of Kevin Email and Kevin Calendar, for the links to what Kevin read |
| `INBOX_DB` | The database file. Default `/data/inbox.db` |
| `INBOX_SOURCES` | The apps that may send. Default `chat,text,email,calendar` |
| `INBOX_SHARED_LOGINS` | Optional: email addresses of logins that several people use. The inbox keeps nothing for them |

### memory-mcp

Kevin's other services use two doors here, with the same two headers as the chat
server (`X-MCP-Secret`, `X-User-Email`):

- `/memories`: GET lists a person's memories. POST adds one, with `content`,
  `source` and `written_by` (`person` or `others`). With `"waits": true` it waits
  for the person's yes.
- `/memories/{name}`: POST `{"keep": true or false}` answers a waiting memory,
  PUT `{"content": "..."}` changes one, and DELETE removes one.

A memory in somebody else's words always waits. The chat model does not see a
waiting memory.

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `MEMORY_DIR` | Where the memory files are kept |
| `MEMORY_OWNERS` | Email addresses, comma-separated, of the people who may save, change or delete memories the whole household sees. Everyone else reads them and keeps memories of their own. Empty: nobody may write a shared memory (new in 0.3.3) |
| `MEMORY_MOVE_OWNERS` | Optional: email addresses whose memories under the old key (before 0.3.0) are moved to the new one at start |
| `MCP_READER` | `1` runs a read-only copy that lists household memories |
| `MCP_READER_SECRET` | Optional, for the read-only copy: callers must send it as `X-MCP-Secret`. Unset, the copy answers anyone who reaches its port, so keep that port off your network (the chart's NetworkPolicy does) |
| `TOOL_DESC_FILE` | Optional: your own wording for the tool descriptions |

### home-guard

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `HA_MCP_URL`, `HA_TOKEN` | Home Assistant's MCP server (`/api/mcp`) and a long-lived token |
| `HOME_OWNERS` | Comma-separated email addresses of the people who get the to-do tools |

### kiwix-mcp

| Variable | Meaning |
| --- | --- |
| `KIWIX_URL` | The kiwix-serve address |
| `KIWIX_BOOK` | The book name, default `wikipedia` |

### web-guard

A web page can tell the chat model to put private facts in an address and
open it. This proxy opens a page only when the whole address came from the
person's own search in the last hour, or from a message they wrote in the
chat. The words of a search still go to the search engines.

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `SEARCH_MCP_URL` | The [mcp-searxng](https://github.com/ihor-sokoliuk/mcp-searxng) address, ending in `/mcp` |
| `LINKS_URL` | Optional: the chat server's helper that lists the links in a person's messages. Unset, only search results open |

## Tests

```sh
./run-tests.sh
```

The tests need only Python 3. The `mcp` package and the network are stood in
by fakes. Each test file runs in its own process, because the services read
their settings when they start.

## Images and releases

`scripts/build-images.sh VERSION` builds every image. To release, change
the number in `VERSION` in a pull request. When it reaches main, the release
workflow tests, publishes `ghcr.io/kevin-the-llm/<service>:<version>` and
creates the GitHub release `v<version>`. Deployments pin a version. No
`latest` tag is published.

## License

Apache License 2.0. See [LICENSE](LICENSE).
