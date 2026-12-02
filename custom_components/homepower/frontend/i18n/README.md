# HomePower panel translations

The HomePower panel (and its Lovelace card) shows its text in the language set in your Home Assistant profile, when
HomePower ships a translation for it. Anything a translation lacks is shown in English.

- `en.js` holds every English text, by key. It is the source for every translation.
- A translation is a file named for its language code, as Home Assistant uses them (`de.js`, `nl.js`, `fr.js`, `pt-BR.js`...).
  A regional language falls back to its base one: Swiss German (`de-CH`) uses `de.js`.

Home Assistant's own parts of HomePower (the setup and Configure forms, entity names, Repairs) are translated separately,
in `custom_components/homepower/translations/<language>.json`, the usual Home Assistant way.

## Adding a language

1. Copy `en.js` to `<code>.js` (for example `de.js`) and translate the texts. Keep the keys as they are. Texts you leave out
   are shown in English, so a translation can be done a part at a time.
2. Add the code to the `LANGS` list at the end of `en.js`: `export const LANGS = ["de"];`
3. Run the checks: `node tests/panel_dom/i18n.mjs` (after `npm install --no-save --prefix tests/panel_dom jsdom@29.1.1 acorn@8.14.0 acorn-walk@8.3.4`
   and `python tests/ha_harness/dump_panel_payload.py tests/panel_dom/payload.json`). They show the whole panel in your
   language and fail if a text lost something it needs.

## Rules for a text

- `{name}` is a value filled in by the panel (a number, a name, a time). Keep every one, spelled the same; move them where
  your language needs them.
- Keep any markup (`<b>…</b>`, `<a href="…">…</a>`, `<br>`) and its attributes as they are; translate only the words.
- Do not add `<`, `>` or `"`: the text goes into the page as it is.
- Some texts are pieces of a sentence that the panel joins (a value, then "of the house today"). If a piece reads badly in your
  language, open an issue: the English can be reworded so it translates well.

## For developers

Text the panel shows is never written into its JavaScript: it is looked up with `_t("key", {values})` (from `panel-util.js`;
the card has its own copy). After adding or changing panel text, write it in English as usual and run

    node tools/i18n_extract.mjs

which moves it into `en.js` and puts the `_t()` call in its place. `node tools/i18n_extract.mjs --check` (run by
`tests/panel_dom/i18n.mjs` in CI) fails while English is written into the panel. Text that must stay English is wrapped in
`en(...)` (written for the maintainer, such as the hardware-report issue sent to GitHub) or `pre(...)` (shown before the
panel's files, translations among them, can have loaded).

The messages HomePower's backend writes (each battery's "why" reason, plan notes, alert texts) are still English: they
are made in Python and will move to keys later.
