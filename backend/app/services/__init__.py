"""Service layer: ORM <-> API schema conversion, persistence of analysis results,
scale / length handling, validation and takeoff assembly. No HTTP concerns here
(handlers in ``app/api`` translate ``errors.NotFound`` / ``errors.InvalidInput``)."""
