# Chat relay: Open Alvary changes in Slack or Microsoft Teams

Open Alvary sends signed webhooks. It does not post to Slack or Teams for you, and it never holds your
chat webhook URL. This folder is a small program you run yourself that takes Open Alvary's webhooks and
posts a short message to a channel.

It is a reference template, not a hosted service. It uses only Python's standard library (3.11 or
later) and imports nothing from this repository, so you can copy `relay.py` to your own server.

## Before you use it

- **A posted message cannot be recalled.** If a record is withdrawn after its change was posted, the
  message stays in the channel until a person deletes it. Neither this program nor Open Alvary can
  remove it.
- **Keep `detail` at `generic`** for any channel whose membership you are not sure of. The message then
  says only that a change of a kind was recorded, with a link to your monitor inbox, where sign-in
  decides who may read it. `detail: "title"` adds the record's title and country.
- The message never carries the change's summary, the names or IDs of your monitors, or their filters.
  Mentions and link previews are switched off.

## Set up

1. Copy `config.example.json` to a file outside any repository and fill it in. The signing secret is
   shown once when you add the webhook endpoint in the console. During a rotation, list the old and the
   new secret. The API key is used to ask Open Alvary whether a change is still served before posting it.
2. Run the receiver behind your own HTTPS on port 443:

   ```bash
   python relay.py serve /path/to/config.json
   ```

3. In the console, under Webhooks, add the receiver's public HTTPS address. Open Alvary sends a
   challenge at once, and the receiver answers it. Attach the monitors it should receive. A webhook
   can only be attached to a monitor that hears of withdrawals.
4. Run the worker every minute, for example from cron:

   ```bash
   python relay.py work /path/to/config.json
   ```

## What it guarantees, and what it does not

| It does | How |
| --- | --- |
| Accept only Open Alvary's webhooks | HMAC-SHA256 over `timestamp.body`, constant-time, within 300 seconds, any current secret |
| Lose nothing it acknowledged | The job and its deduplication record are committed to SQLite before the 2xx answer; the answer never waits for Slack or Teams |
| Post a change once per destination | Deduplicated by delivery ID, and by feed epoch, event ID and revision |
| Not post what is no longer served | Before every attempt it reads the change again from the API; a missing change, a newer revision or another feed epoch is suppressed |
| Call only the destination you configured | HTTPS on port 443, every resolved address public, connected to the address it checked, redirects not followed |
| Keep secrets out of logs | Logs hold job numbers and outcomes only: no body, secret, key or URL |

It does not make chat delivery exactly-once: if the chat service accepts a post and the answer is lost,
the next attempt posts again. It does not remove messages. It does not retry a destination it judged
unsafe.

## Files

- `relay.py`: the receiver and the worker.
- `config.example.json`: the settings, with placeholders.

The checks that go with it are in `tests/test_chat_relay_example.py` in this repository.
