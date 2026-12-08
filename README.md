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
| `errand-runner` | Errands ("tell me when..."), daily nudges, Home Assistant to-dos and calendar, quick house commands, weather, music, maps, the app finder, timers and alarms, speech in and out | 9500 (MCP), 9501 (app API) |
| `home-guard` | Passes Home Assistant's own MCP tools to the chat, with the to-do tools kept for owners | 9810 |
| `image-mcp` | Pictures, picture edits and short videos with ComfyUI | 9300 |
| `memory-mcp` | Facts the household asks Kevin to remember | 9400 |
| `kiwix-mcp` | Wikipedia answers from an offline Kiwix copy | 9600 |

## How a caller proves who it is

The chat server sends two headers with every tool call:

- `X-MCP-Secret`: a shared secret, the same value as `MCP_TRUSTED_SECRET` in
  each service.
- `X-User-Email`: the signed-in person's email. Its part before the `@`, made
  lowercase, is that person's key.

The model never sets these headers, so it cannot act as someone else. A call
without the right secret is refused.

The errand runner's app API is different. The app sends the person's chat
login, and the errand runner asks the chat server (`CHAT_URL`) whose login it
is. Only keys listed in `ERRAND_OWNERS` get errands. Every signed-in account
gets the voice doors.

A person's key is only the part of the email before the `@`, so
`jane@example.com` and `jane@other.example` are the same person to Kevin.
Keep sign-up closed on the chat server and make every account yourself: an
account with an owner's name before the `@` gets that owner's errands,
memories and to-do tools. An Open WebUI account that still waits for the
admin's yes ("pending") is refused.

## Settings

Every setting is an environment variable. The defaults suit the Helm chart.

### errand-runner

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `ERRAND_OWNERS` | Comma-separated person keys who may have errands |
| `CHAT_URL` | The chat server, to check app logins and reach the nudge model |
| `CHAT_SERVER` | `librechat` (default) or `openwebui` |
| `NUDGE_AGENT_ID`, `NUDGE_API_KEY` | A tool-less LibreChat agent or Open WebUI model that words the nudges, and an API key. Unset means plain wording |
| `NUDGE_HOURS` | Hours for the planned nudges, default `6,17` |
| `HA_URL`, `HA_TOKEN` | Home Assistant and a long-lived token |
| `ERRAND_TODO`, `ERRAND_CALENDAR` | Kevin's own to-do list and calendar in Home Assistant |
| `VOICE_STT`, `VOICE_TTS` | Home Assistant's speech-to-text and Piper text-to-speech entities |
| `MEMORY_URL`, `MEMORY_READER_URL` | memory-mcp, full and read-only, for dated memories in nudges |
| `MCP_READER_SECRET` | Optional: the read-only memory copy's secret, when it has one |
| `PUSH_TOPICS_FILE`, `PUSH_DRY_RUN` | Each person's ntfy topic. Dry run is on until set to `0` |
| `QUIET_FROM`, `QUIET_TO` | The household's quiet hours |
| `OWN_STORE_INDEX` | Optional: your own F-Droid store's `index-v2.json`, shown before Google Play |
| `TZ` | Your time zone. Reminders and quiet hours use local time |

### image-mcp

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `COMFYUI_URL`, `OLLAMA_URL` | ComfyUI, and Ollama for the prompt checks |
| `CHECK_MODEL` | The Ollama model that checks prompts |
| `GPU_SWAP` | `1` unloads Ollama's models while a picture is made on the same card |
| `VIDEO_FILE` | A file listing the person keys who may make videos |
| `PICTURES_URL` | The service that hands over the picture a person sent in the chat, for edits |
| `VIDEO_PUBLIC_URL` | The public address finished videos are served from |

### memory-mcp

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `MEMORY_DIR` | Where the memory files are kept |
| `MCP_READER` | `1` runs a read-only copy that lists household memories |
| `MCP_READER_SECRET` | Optional, for the read-only copy: callers must send it as `X-MCP-Secret`. Unset, the copy answers anyone who reaches its port, so keep that port off your network (the chart's NetworkPolicy does) |
| `TOOL_DESC_FILE` | Optional: your own wording for the tool descriptions |

### home-guard

| Variable | Meaning |
| --- | --- |
| `MCP_TRUSTED_SECRET` | The shared secret from the chat server |
| `HA_MCP_URL`, `HA_TOKEN` | Home Assistant's MCP server (`/api/mcp`) and a long-lived token |
| `HOME_OWNERS` | Comma-separated person keys who get the to-do tools |

### kiwix-mcp

| Variable | Meaning |
| --- | --- |
| `KIWIX_URL` | The kiwix-serve address |
| `KIWIX_BOOK` | The book name, default `wikipedia` |

## Tests

```sh
./run-tests.sh
```

The tests need only Python 3. The `mcp` package and the network are stood in
by fakes. Each test file runs in its own process, because the services read
their settings when they start.

## Images and releases

`scripts/build-images.sh VERSION` builds all five images. To release, change
the number in `VERSION` in a pull request. When it reaches main, the release
workflow tests, publishes `ghcr.io/kevin-the-llm/<service>:<version>` and
creates the GitHub release `v<version>`. Deployments pin a version. No
`latest` tag is published.

## License

Apache License 2.0. See [LICENSE](LICENSE).
