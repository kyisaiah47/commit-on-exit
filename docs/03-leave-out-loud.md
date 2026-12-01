[← Back to README](../README.md)

# 3. Leave out loud

*Work can stay uncommitted only with a recorded reason that the agent says to the human.*

<img src="../assets/rule-3.png" width="100%" alt="The image has three panels. In panel 1, the robot walks toward the exit and silently leaves an open grey box behind, and a red X marks it. In panel 2, the robot hands a green note card to a human hand. In panel 3, the hand holds the note while the robot walks out, and the grey box stays on the floor.">

An agent leaves work uncommitted because it forgot most of the time. A diff can also hold a secret, contain a deliberate experiment, or await a human's review. A guard with no escape gets switched off when it blocks valid work. The guard provides one escape, and that escape requires the agent to record a reason and tell the human.

## The rule

The agent runs `leave` with its session id, the repo and a specific reason:

```sh
python3 ~/.commit-on-exit/commit_on_exit.py leave --session-id 7f3c... ~/code/api \
  "the diff contains a test API key that must not reach the remote"
```

`leave` records the reason, and the next stop goes through for that repo. The block message prints the exact command with the session id filled in.

## The reason must reach the human

A recorded reason that the human never hears is the silent leftover this pattern prevents. The hook reads the agent's final message from the `last_assistant_message` field when the host sends one or from the transcript otherwise. If the final message does not contain the recorded reason, the hook blocks once more:

```text
You left work uncommitted on purpose. The human has to hear why in your final message.
Say each reason below in your final reply, in these words:

  /home/you/code/api: the diff contains a test API key that must not reach the remote
```

The hook reminds the agent once per session, so a message that paraphrases the reason does not cause another block.

## What is not a reason

`leave` refuses the shortcut itself as a reason and refuses a reason too short to say anything:

| Reason | Accepted? |
|--------|-----------|
| `the diff contains a test API key that must not reach the remote` | yes |
| `half of a two-step migration; the second half needs the new column first` | yes |
| `out of scope` | no |
| `not asked to commit` | no |
| `will do it later` | no |
| `follow-up` | no |
| `wip` | no, under 25 characters |

## A leave applies to one session and expires

A leave belongs to the session that wrote it. Another session working in the same repo is still blocked on its own work. A leave expires after `leave_ttl_minutes` (default 120), so it never becomes a standing exemption for the repo. `leave` refuses a request without a session id.

```python
if len(parts) != 4 or parts[2] != sid or not parts[3].strip():
    continue
age = time.time() - float(parts[0])
if 0 <= age <= ttl:
    found[parts[1]] = parts[3].strip()
```

---

[← Prev](02-only-your-own-work.md) (2. Only your own work) | [Next →](04-nothing-is-destroyed.md) (4. Nothing is destroyed)
