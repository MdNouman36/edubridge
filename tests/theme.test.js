const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const themeSource = fs.readFileSync(
  path.join(__dirname, "..", "static", "js", "theme.js"),
  "utf8",
);

function createThemeHarness({ stored = null, systemDark = false, storageUnavailable = false } = {}) {
  const documentListeners = {};
  const mediaListeners = {};
  const controlListeners = [{}, {}];
  const writes = [];
  const root = { dataset: {}, style: {} };
  const meta = { attributes: {}, setAttribute(name, value) { this.attributes[name] = value; } };
  const controls = [0, 1].map((index) => ({
    value: "",
    addEventListener(name, handler) { controlListeners[index][name] = handler; },
  }));
  const media = {
    matches: systemDark,
    addEventListener(name, handler) { mediaListeners[name] = handler; },
  };
  const storage = {
    getItem() {
      if (storageUnavailable) throw new Error("Storage unavailable");
      return stored;
    },
    setItem(key, value) {
      if (storageUnavailable) throw new Error("Storage unavailable");
      writes.push([key, value]);
    },
  };
  const document = {
    readyState: "loading",
    documentElement: root,
    addEventListener(name, handler) { documentListeners[name] = handler; },
    querySelector(selector) { return selector === 'meta[name="theme-color"]' ? meta : null; },
    querySelectorAll(selector) { return selector === "[data-theme-select]" ? controls : []; },
  };
  const window = {
    localStorage: storage,
    matchMedia() { return media; },
  };

  vm.runInNewContext(themeSource, { document, window });
  return { controls, controlListeners, documentListeners, media, mediaListeners, meta, root, writes };
}

test("restores a saved theme, synchronizes controls, and persists a new choice", () => {
  const app = createThemeHarness({ stored: "dark" });
  assert.equal(app.root.dataset.theme, "dark");
  assert.equal(app.root.dataset.themeChoice, "dark");
  assert.equal(app.root.dataset.bsTheme, "dark");

  app.documentListeners.DOMContentLoaded();
  assert.equal(app.controls[0].value, "dark");
  assert.equal(app.controls[1].value, "dark");
  app.controls[0].value = "light";
  app.controlListeners[0].change();

  assert.equal(app.root.dataset.theme, "light");
  assert.equal(app.root.dataset.bsTheme, "light");
  assert.equal(app.controls[1].value, "light");
  assert.deepEqual(app.writes, [["edubridge-theme", "light"]]);
  assert.equal(app.meta.attributes.content, "#f7f8fa");
  assert.equal(createThemeHarness({ stored: app.writes[0][1] }).root.dataset.theme, "light");
});

test("system default follows operating system changes", () => {
  const app = createThemeHarness({ systemDark: true });
  assert.equal(app.root.dataset.themeChoice, "system");
  assert.equal(app.root.dataset.theme, "dark");
  assert.equal(app.root.dataset.bsTheme, "dark");

  app.documentListeners.DOMContentLoaded();
  assert.equal(app.controls[0].value, "system");
  assert.equal(app.controls[1].value, "system");
  app.media.matches = false;
  app.mediaListeners.change();
  assert.equal(app.root.dataset.theme, "light");
  assert.equal(app.root.dataset.bsTheme, "light");

  app.controls[0].value = "system";
  app.controlListeners[0].change();
  assert.equal(app.root.dataset.themeChoice, "system");
  assert.deepEqual(app.writes.at(-1), ["edubridge-theme", "system"]);
});

test("theme selection remains usable when local storage is unavailable", () => {
  const app = createThemeHarness({ storageUnavailable: true });
  assert.equal(app.root.dataset.theme, "light");
  app.documentListeners.DOMContentLoaded();
  app.controls[0].value = "dark";
  app.controlListeners[0].change();
  assert.equal(app.root.dataset.theme, "dark");
  assert.deepEqual(app.writes, []);
});

test("migrates a saved legacy theme to its closest supported palette", () => {
  const legacyDark = createThemeHarness({ stored: "neon-dark" });
  assert.equal(legacyDark.root.dataset.theme, "dark");
  assert.equal(legacyDark.root.dataset.themeChoice, "dark");
  assert.deepEqual(legacyDark.writes, [["edubridge-theme", "dark"]]);

  const legacyLight = createThemeHarness({ stored: "forest" });
  assert.equal(legacyLight.root.dataset.theme, "light");
  assert.equal(legacyLight.root.dataset.themeChoice, "light");
  assert.deepEqual(legacyLight.writes, [["edubridge-theme", "light"]]);
});

test("rejects retired palette values selected by an outdated control", () => {
  const app = createThemeHarness();
  app.documentListeners.DOMContentLoaded();
  app.controls[0].value = "neon-dark";
  app.controlListeners[0].change();

  assert.equal(app.root.dataset.themeChoice, "system");
  assert.equal(app.root.dataset.theme, "light");
  assert.deepEqual(app.writes, []);
});
