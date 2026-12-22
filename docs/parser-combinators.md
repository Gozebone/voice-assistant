# Parser combinators

Parser programs live in `services/ha-bridge/config/default_parsers.json`
(defaults) and `PARSERS_FILE` (live overrides). A program is a small graph:

```json
{
  "ru_number": {
    "entry": "n2",
    "nodes": [
      {"id": "n0", "type": "parser_digits"},
      {"id": "n1", "type": "parser_number_words"},
      {"id": "n2", "type": "parser_choice"}
    ],
    "edges": [
      {"from": "n2", "to": "n0", "port": "branch:0"},
      {"from": "n2", "to": "n1", "port": "branch:1"}
    ]
  }
}
```

## Node types

| Type | Purpose |
| --- | --- |
| `parser_literal` | Match a literal string; optional whitespace control |
| `parser_regex` | Match a regex and optionally take a capture group |
| `parser_lexicon` | Match one of a set of words/phrases and return its value |
| `parser_digits` | Parse an integer written with digits |
| `parser_number_words` | Parse Russian number words |
| `parser_sequence` | Run child ports `item:0..n` in order |
| `parser_choice` | Try `branch:0..n` in order, first success wins |
| `parser_repeat` | Repeat a child port with min/max bounds |
| `parser_optional` | Try a child and succeed with a default if absent |
| `parser_capture` | Store the child's match into a named field |
| `parser_ref` | Invoke another named parser program |
| `parser_any` | Consume up to the end or a terminator |

## Semantics

- The state tracks position and a capture dictionary.
- Nodes return success/failure plus a new position; sequence backtracks if a
  child fails unless configured otherwise.
- `parser_apply` runs a named entry against the normalized user text, stores
  the result to `field`, and optionally provides a default. Required parsers
  fail the rule if no match is found.
- Parser references are validated at load time so missing or cyclic parser
  references are rejected before serving traffic.
- The admin UI exposes both structured parser graphs and JSON fallback, and
  includes reusable programs such as `ru_number`, `ru_duration`,
  `timer_name`, `timer_operation`, `music_query`, `latest_music_artist`,
  `latest_music_kind` and `alarm_*`.
