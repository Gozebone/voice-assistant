# Graph editor

The admin UI is served at `/admin` and uses `/admin/api/*` with the bridge key.
It loads rules from `INTENTS_FILE` (or defaults), parser programs from
`PARSERS_FILE`, and never executes real actions in the test panel.

## Rule structure

```json
{
  "id": "timer",
  "enabled": true,
  "priority": 1060,
  "match": {"type": "regex", "value": "\\bтаймер\\b"},
  "entry": "p_duration",
  "nodes": [],
  "edges": [],
  "params": {},
  "examples": ["поставь таймер на 30 минут"]
}
```

- `match`: `any`, `all`, `regex`, `equals`, `prefix`, `contains`, etc.
- `nodes`: typed nodes with stable ids.
- `edges`: directed transitions. Router outputs use `case`; parser container
  outputs use `port` (`item:0`, `branch:1`, ...).
- `entry`: first execution node.
- `params`: per-rule config used by selectors/bindings.
- Priority orders matching rules; higher values run first.

## Node types

- **Parser**: `parser_apply` starts a parser expression and stores a field.
- **Parser expression**: `parser_sequence`, `parser_choice`,
  `parser_repeat`, `parser_optional`, `parser_literal`, `parser_regex`,
  `parser_lexicon`, `parser_digits`, `parser_number_words`, `parser_capture`,
  `parser_ref`, `parser_any`.
- **Flow**: `router` selects by field/config/extracted value.
- **Action**: `mcp_call`, `ha_service`, `http_json`, `local`, `reply`.
- **Bindings**: argument values can be literal, field, config, selector,
  extractor, transform, or optional.

## Editing workflow

1. **Load** rules/parsers from the bridge.
2. Select a rule to see the graph and form-driven panels.
3. Use **Dry run / Test** (`POST /admin/api/test`) to preview matched fields and
   the final action without side effects.
4. Save through the API; validation rejects invalid node types, unknown
   references, cycles, bad bindings and invalid parser programs.
5. Use **Reload** to re-read the persisted file.

The interface is intentionally text-only: the Voice Admin menu uses no emoji.
