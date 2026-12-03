from __future__ import annotations

import base64

import anthropic
from pydantic import BaseModel, Field

MODEL = "claude-sonnet-5-5"


# ---------- structured output schemas ----------

class GermanCard(BaseModel):
    german: str = Field(description="Dictionary form, formatted like a textbook vocab list")
    english: str = Field(description="English translation")


class GermanResult(BaseModel):
    cards: list[GermanCard]


class Seg(BaseModel):
    text: str = Field(description="A chunk of the text")
    reading: str = Field(description="Hiragana reading if `text` is kanji, otherwise empty string")


class SentSeg(BaseModel):
    text: str
    reading: str = Field(description="Hiragana reading if `text` is kanji, otherwise empty string")
    target: bool = Field(description="True if this chunk is part of the vocabulary word being studied")


class JapaneseCard(BaseModel):
    word_segments: list[Seg]
    meaning: str = Field(description="Short English meaning(s), comma separated")
    sentence_segments: list[SentSeg]
    sentence_meaning: str = Field(description="Natural English translation of the sentence")


class JapaneseResult(BaseModel):
    cards: list[JapaneseCard]


GERMAN_PROMPT = """You make German vocabulary flashcards for a B1 learner (native language: English).

From the input, find the German word(s) to learn and output one card per word.
Formatting rules for the `german` field (match a textbook vocab list):
- Nouns: article + noun + comma + plural ending, e.g. "das Abgas, -e", "der Apfel, ̈-", "die Stadt, ̈-e",
  "das Auto, -s", "der Lehrer, -". Singular-only nouns: "das Benzin (Sg.)". Plural-only: "die Leute (Pl.)".
- Verbs: infinitive, e.g. "brennen", "anbauen". Reflexive: "sich bewerben". Add a preposition if it is
  typically used with one: "sich freuen (auf + A)".
- Adjectives/adverbs/others: base form.
- Fix spelling/inflection: if the input shows an inflected form ("brannte", "Abgasen"), give the dictionary form.
Rules for `english`: concise. Verbs start with "to" ("to burn"); nouns without article unless it helps;
give 1-3 meanings separated by commas only if they're common.
Skip duplicates and anything that isn't a German word to learn."""

JAPANESE_PROMPT = """You make Japanese vocabulary flashcards (Kaishi 1.5k style) for an English-speaking learner.

From the input, find the Japanese word(s) to learn and output one card per word, in dictionary form.

word_segments: the word split into chunks. Every chunk containing kanji gets its hiragana `reading`;
pure kana chunks get reading "". Put okurigana in separate kana chunks. Use whole compounds where the
reading belongs to the compound (e.g. 迷子 -> まいご, 今日 -> きょう), e.g.
  迷子になる -> [{"text":"迷子","reading":"まいご"},{"text":"になる","reading":""}]
  突き付ける -> [{"text":"突","reading":"つ"},{"text":"き","reading":""},{"text":"付","reading":"つ"},{"text":"ける","reading":""}]
  あいつ -> [{"text":"あいつ","reading":""}]
Use the reading that matches the most common meaning (e.g. 事 -> こと).

meaning: short English meaning(s), comma separated, like a dictionary gloss (e.g. "thing, incident", "that guy").

Sentence: write ONE natural, simple example sentence (around JLPT N5-N4 grammar, polite or plain form, 8-20 characters
is ideal) that clearly shows the word's meaning. Prefer common vocabulary. Split it into sentence_segments
the same way (kanji chunks with readings, kana chunks with ""), mark the chunks that make up the target word
(as conjugated in the sentence, including its okurigana) with target=true, everything else target=false.
Punctuation goes in kana chunks. The segments concatenated must equal the sentence exactly.

sentence_meaning: natural English translation.
Skip duplicates and anything that isn't Japanese vocabulary."""


# ---------- furigana formatting (Anki "Word[reading]" syntax) ----------

def _ruby(seg) -> str:
    return f"{seg.text}[{seg.reading}]" if seg.reading else seg.text


def _join(pieces: list[tuple[str, bool]]) -> str:
    """pieces: (text, is_ruby). Anki needs a space before a ruby base unless it follows start/'>'/' '."""
    out = ""
    for text, is_ruby in pieces:
        if is_ruby and out and not out.endswith((" ", ">")):
            out += " "
        out += text
    return out


def word_fields(segs: list[Seg]) -> dict:
    return {
        "word": "".join(s.text for s in segs),
        "reading": "".join(s.reading or s.text for s in segs),
        "furigana": _join([(_ruby(s), bool(s.reading)) for s in segs]),
    }


def sentence_fields(segs: list[SentSeg]) -> dict:
    plain, furi = [], []
    prev_target = False
    for s in segs:
        if s.target and not prev_target:
            plain.append(("<b>", False)); furi.append(("<b>", False))
        if not s.target and prev_target:
            plain.append(("</b>", False)); furi.append(("</b>", False))
        plain.append((s.text, False))
        furi.append((_ruby(s), bool(s.reading)))
        prev_target = s.target
    if prev_target:
        plain.append(("</b>", False)); furi.append(("</b>", False))
    return {"sentence": _join(plain), "furigana": _join(furi)}


# ---------- Claude call ----------

def _content(images: list[tuple[str, bytes]], text: str, extra: str) -> list[dict]:
    content: list[dict] = []
    for media_type, data in images:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": media_type,
                       "data": base64.standard_b64encode(data).decode()},
        })
    req = []
    if images:
        req.append("Read the word(s) from the screenshot(s) above.")
    if text.strip():
        req.append(f"Words typed by the user:\n{text.strip()}")
    if extra.strip():
        req.append(f"Extra instructions from the user: {extra.strip()}")
    content.append({"type": "text", "text": "\n\n".join(req)})
    return content


def generate(lang: str, images: list[tuple[str, bytes]], text: str, extra: str, api_key: str | None) -> list[dict]:
    if not images and not text.strip():
        raise ValueError("Paste a screenshot or type some words first.")
    client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
    schema = GermanResult if lang == "german" else JapaneseResult
    resp = client.beta.messages.parse(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=GERMAN_PROMPT if lang == "german" else JAPANESE_PROMPT,
        messages=[{"role": "user", "content": _content(images, text, extra)}],
        output_format=schema,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request.")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Too many words at once - try a smaller screenshot.")
    result = resp.parsed_output

    if lang == "german":
        return [{"German": c.german, "English": c.english} for c in result.cards]

    cards = []
    for c in result.cards:
        w = word_fields(c.word_segments)
        s = sentence_fields(c.sentence_segments)
        cards.append({
            "Word": w["word"],
            "Word Reading": w["reading"],
            "Word Meaning": c.meaning,
            "Word Furigana": w["furigana"],
            "Sentence": s["sentence"],
            "Sentence Meaning": c.sentence_meaning,
            "Sentence Furigana": s["furigana"],
        })
    return cards
