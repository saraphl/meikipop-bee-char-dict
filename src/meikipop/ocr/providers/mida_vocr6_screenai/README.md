# mida + VOCR6 + Screen AI (local)

The [mida + VOCR6](../mida_vocr6/README.md) provider with Chrome Screen AI as a second opinion. Needs both providers set
up.

1. mida + VOCR6 read every line, and VOCR6 gives each character a confidence.
2. If any kana or kanji is below `THRESHOLD` (0.95), Screen AI reads the area around all such lines in one call.
   Unsure punctuation and Latin never trigger it.
3. Each unsure kana or kanji is replaced by the Screen AI character nearest its cell's center (taken only from a Screen
   AI line running through the same line), if that one is a different kana or kanji with a higher confidence
   (plus `MARGIN`).
4. Such a character with no Screen AI character in its cell is dropped if its center sits on the glyph Screen AI read
   as its neighbor, and there is nothing between its two neighbors' Screen AI characters (VOCR6 sometimes reads one glyph
   as two, e.g. 梳 as 梳流).

Replacements and drops are logged at INFO level (`Screen AI: 覧 (0.62) -> 鷺 (1.00) in 覧沢`,
`Screen AI: 流 (0.59) -> nothing in 梳流かし`), once until they change between scans; kept characters at DEBUG.

When VOCR6 is sure of everything, Screen AI never runs and the speed is that of mida + VOCR6. Otherwise one scan costs
about one extra Screen AI call (~100-150 ms).

## Limits

- A character VOCR6 skipped is not added, and one Screen AI skipped can't be compared.
- A confident VOCR6 misread is never checked.
