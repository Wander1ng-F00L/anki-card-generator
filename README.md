# Anki Card Maker

Paste a screenshot (or type words) → Claude reads the words and fills in the card → review/edit → add to Anki.

- **German**: one note per word in your German note type → Anki makes both cards (DE → EN and EN → DE).
  Fields: German (formatted like `das Abgas, -e`, verbs in infinitive), English, Section (set once in the app).
- **Japanese**: one note per word in your Kaishi note type with Word, Word Reading, Word Meaning,
  Word Furigana, Sentence (word in **bold**), Sentence Meaning, Sentence Furigana. Audio fields are left empty.

## Setup (once)
1. In Anki: Tools → Add-ons → Get Add-ons → code `2055492159` (AnkiConnect) → restart Anki.
2. Get a Claude API key at https://platform.claude.com and paste it into the app's "Claude API key" box
   (it's saved to `.env`), or copy `.env.example` to `.env` and put the key there.
   `.env` is git-ignored; `config.json` only holds deck/note-type settings and is safe to commit.

## Use
1. Open Anki, then double-click `start.bat` (or run `python app.py`). The app opens at http://127.0.0.1:5757.
2. Pick the German or Japanese tab. Deck and note type are auto-detected; change them in the dropdowns if needed.
3. Win+Shift+S to snip a screenshot, then Ctrl+V in the app. Optionally add instructions like "only the underlined words".
4. Generate cards → fix anything you want → Add selected to Anki. Words already in the deck are skipped.

Uses Claude Sonnet 5.5 (`cards.py`, `MODEL`). Each screenshot costs roughly 1–2 cents of API credit.
