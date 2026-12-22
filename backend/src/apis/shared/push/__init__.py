"""Push notifications for inbox rows (docs/specs/push-notifications.md).

``config`` reads the deployment's APNs settings, ``rules`` decides what a row
pushes (its urgency, its text, the APNs request), ``apns`` talks to Apple, and
``sender`` joins them for the push-sender Lambda. Nothing here is on the turn
path, and nothing here imports FastAPI, so the Lambda image copies the package
whole.
"""
