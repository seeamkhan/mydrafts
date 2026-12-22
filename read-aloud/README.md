# read-aloud

A READ button for any HTML page. One JavaScript file, no install, no account,
no server, no cost: it uses the voice already in the browser.

## Use it

Copy `read-aloud.js` next to your page and add one line before `</body>`:

```html
<script src="read-aloud.js" defer></script>
```

Or let the helper do it:

```sh
python3 add_read_aloud.py page.html            # one page
python3 add_read_aloud.py site/                # every .html in a folder
python3 add_read_aloud.py --inline page.html   # keep the page a single file
```

Open `demo.html` to try it.

## The buttons

| Button | Does |
|---|---|
| READ | Starts from the top, or from the first paragraph on screen if you scrolled down |
| PAUSE / RESUME | Stops, then starts again at the same paragraph |
| STOP | Ends and goes back to the start |
| 1x | Speed: 0.75x to 2x. Remembered in that browser |

The paragraph being read is highlighted and kept on screen.

## Options

Attributes on the script tag, all optional:

| Attribute | Default | Meaning |
|---|---|---|
| `data-root` | `main`, then `article`, then the whole page | CSS selector for what to read |
| `data-skip` | none | Extra CSS selectors never to read, like `.log,.ad` |
| `data-mount` | floating, top right | Put the buttons inside this element |
| `data-lang` | the page's `lang`, then the browser's | Voice language, like `fr` |

Put `data-read-aloud="off"` on any element to leave it out.

## Good to know

- Only text that is showing is read. Closed `<details>` and hidden parts are not.
- Code blocks, menus, footers, buttons and form fields are skipped.
- A voice on the device is always picked first, so the text stays there. If the
  device has no voice for the language, the browser may use an online one, and
  then the text goes to that service.
- No speech support in the browser means no button, and the page is unchanged.

## Tests

```sh
python3 -m unittest discover -s tests
```

`project-cockpit` ships its own copy in `project-cockpit/templates/read-aloud.js`
so it stays self-contained. Its tests fail if the two copies differ.
