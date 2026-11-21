# Mapping Specification — {{ITEM_NAME}} / {{MAP_COMPONENT_NAME}}

**Input message:** {{SOURCE_PROFILE}}   **Output:** {{TARGET_PROFILE}}   **Source:** {{SOURCE_LOCATION}}

One Map per input message. Lookups and external calls for individual fields are made inside
this map, not as separate steps around it.

| Source Field | Target Field | Transform / Function | Lookup / External Call | Default | Condition | Notes |
|---|---|---|---|---|---|---|
| {{SOURCE_FIELD}} | {{TARGET_FIELD}} | {{TRANSFORM}} | {{LOOKUP_OR_CALL}} | {{DEFAULT}} | {{CONDITION}} | {{NOTES}} |
