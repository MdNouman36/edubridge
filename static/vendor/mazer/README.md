# Mazer assets

EduBridge vendors compiled Mazer 2.3.1 / Bootstrap 5.3.3 CSS and referenced font files from the official repository: https://github.com/zuramai/mazer (docs assets at commit `82f55fb2510d534d03136d92c9a17711a111267a`).

These styles are loaded only for the student dashboard pilot. EduBridge’s `static/js/theme.js` remains the single theme controller; its resolved Light/Dark value is mirrored to `data-bs-theme` for Mazer CSS. No Mazer JavaScript is loaded.

Mazer is licensed under MIT; see `LICENSE`.
