# Views blocked pending host contract freeze

Declarative view schemas are intentionally not included in this P0 package slice.
The Workbench ToolViewHost schema, controlled review form events, artifact projection,
and `waiting` semantics must be frozen by the host owner before a view manifest or
view JSON is committed.
