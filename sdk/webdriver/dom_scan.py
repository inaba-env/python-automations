"""画面の走査。いま開いている画面から、要素とその XPath を集める。

Runner を書く前に対象の画面の XPath を調べるときや、画面の中身を見て次の操作を決めるときに使う。
DOM を走査する JavaScript（`_dom_scan_script.py`）を `execute_script` で **1 回だけ** 流して結果を受け取る。

| 関数 | 集めるもの |
|---|---|
| `interactive_candidates` | 操作できる要素（入力欄・ボタン・リンク・選択欄など） |
| `repeated_groups` | 同じ形で繰り返し並ぶ要素のまとまり（検索結果の各行など） |
| `text_chunks` | 文字の塊（表の値・dl の値・段落など）と、その見出し |
| `page_text` | 見えている文字 |

## XPath の組み立て規則

候補ごとに、作った XPath が**その要素 1 つだけに一致する**ことを JS の中で `document.evaluate` して
確かめ、一致しなければ次の手がかりへ進む。

1. 安定した id（連番・ハッシュ・フレームワークの接頭辞らしいものは使わない）
2. 呼び出し側の手がかり（表の「見出しセル → 値セル」、dl の「dt → dd」）
3. name（radio / checkbox は name + value を先に）
4. ラベル文言（`<label for>` の文言から id を引く形、包含 label）・aria-label・placeholder・title
5. ボタン・リンクの文字、ボタン型 input の value
6. 安定したクラス
7. 1〜6 の前に、手がかりのある祖先（id・form の name・安定したクラス）を付けたもの
8. 近くの見出しからの相対（`//h2[...]/following::input[1]`。scope の中では範囲外に出るので使わない）
9. 最後に位置（手がかりのある祖先からの子の位置、無ければ `(//input)[5]`。scope の中では範囲からの子の位置）

絶対パス（`/html/body/div[3]/...`）は作らない。文字列リテラルは `'` / `"` の両方を含むとき
`concat()` で組む。XPath に埋める文字は XPath の `normalize-space()` と同じ正規化をして比べる。

## scope_xpath

`scope_xpath` を渡すと、その要素の内側だけを走査し、XPath はその要素からの相対（`./` か `.//`
始まり）で返す。範囲の要素そのものは `./self::tr` の形で返す。文書全体で使うときは、先頭の `.` を
範囲の XPath に置き換えてつなぐ（`(//tr)[2]` と `.//td[3]` なら `(//tr)[2]//td[3]`）。渡さなければ文書全体で使える XPath を返す
（位置を使う最後の手段は `(//input)[5]` のように `/` で始まらない形になることがある）。

## 失敗

走査の結果が不正なとき・範囲の要素が無いとき・範囲の XPath が不正なときは `DomScanError` を投げる。
JavaScript の実行そのものの失敗（Selenium の `WebDriverException`）は包まずにそのまま通す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar

from ._dom_scan_script import DOM_SCAN_SCRIPT

if TYPE_CHECKING:
    from .driver import WebDriverSession

_T = TypeVar("_T")

# 画面に重ねる層（目印の枠など）に付ける属性。走査はこの属性の付いた要素を、走査の前に外す。
# 層を重ねる側は、この属性を付けておけば、外し損ねても走査の結果に混ざらない。
OVERLAY_ATTRIBUTE = "data-tsh-highlight"

# page_text の既定の上限（文字数）。
DEFAULT_PAGE_TEXT_MAX_CHARS = 4000

# --- 上限値（走査の結果の量と、走査にかかる時間を抑える） ---
# 候補 1 つの文字・ラベル・属性値の上限。
_CANDIDATE_TEXT_MAX_CHARS = 80
# 操作候補の件数の上限。
_MAX_CANDIDATES = 300
# 繰り返しの件数の上限。超えたら項目数の多いものを残す。
_MAX_GROUPS = 30
# 繰り返し 1 つあたりの見本の件数と、見本 1 件の文字数。
_GROUP_SAMPLE_COUNT = 3
_GROUP_SAMPLE_MAX_CHARS = 80
# 文字の塊 1 つの文字数・見出しの文字数・塊の件数の上限。
_CHUNK_TEXT_MAX_CHARS = 300
_CHUNK_HEADING_MAX_CHARS = 80
_MAX_CHUNKS = 300
# XPath に埋め込む文字（ラベル・ボタンの文字など）の長さの上限。長い文字は変わりやすい。
_XPATH_TEXT_MAX_CHARS = 60
# select の属性に載せる選択肢の件数。
_SELECT_OPTIONS_SAMPLE = 10
# 手がかりとして前に付ける祖先の数・見出しから数える要素の数・近くの文字をラベルとみなす長さ。
_MAX_ANCHOR_ANCESTORS = 4
_HEADING_FOLLOW_MAX = 10
_NEAR_LABEL_MAX_CHARS = 30
# 近くの文字を探すときに遡る祖先の段数。
_NEAR_LABEL_DEPTH = 3
# 繰り返しを探すときに見る要素数の上限（巨大な画面で走査が終わらないのを防ぐ）。
_MAX_SCAN_ELEMENTS = 20000


class DomScanError(Exception):
    """画面の走査に失敗した（結果が不正・範囲の要素が無い・範囲の XPath が不正）。"""


@dataclass(frozen=True)
class ElementCandidate:
    """操作できる要素（入力欄・ボタン・リンク・選択欄など）。"""

    xpath: str
    tag: str
    text: str = ""
    # <label for>・aria-label・placeholder・title などから組み立てた、人が読む名前。
    label: str | None = None
    # type / name / id / role / value など、要素を見分ける手がかりになる属性だけ。
    attributes: Mapping[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        """人が読む 1 行の説明（タグ・ラベル・文字・属性）。"""
        parts = [f"<{self.tag}>"]
        if self.label:
            parts.append(f"ラベル: {self.label}")
        if self.text:
            parts.append(f"文字: {self.text}")
        for key, value in self.attributes.items():
            parts.append(f"{key}={value}")
        return " ".join(parts)


@dataclass(frozen=True)
class ElementGroup:
    """同じ形で繰り返し並ぶ要素のまとまり（検索結果の各行など）。"""

    # すべての項目に一致する XPath。i 件目（1 始まり）は f"({item_xpath})[{i}]"。
    # scope 付きで集めたときは相対 XPath なので、scope の XPath とつないでから使う。
    item_xpath: str
    count: int
    # 先頭の数件の文字。
    sample_texts: Sequence[str] = ()

    def describe(self) -> str:
        """人が読む 1 行の説明（件数と見本の文字）。"""
        samples = " / ".join(self.sample_texts)
        return f"{self.count} 件の繰り返し: {samples}"


@dataclass(frozen=True)
class TextChunk:
    """画面を意味のある塊に切ったもの。

    「見出しセル | 値セル」の表の行と dl の dt/dd の組は、`xpath` が**値の要素**を指し、
    キーは `heading` に入る。そのため `xpath` の要素の文字は値だけになる。
    """

    xpath: str
    text: str
    # 塊の上にある見出し（無ければ None）。見出しが無いと住所の文字列だけでは何の値か分からないため付ける。
    heading: str | None = None

    def describe(self) -> str:
        """人が読む 1 行の説明（見出しと文字）。"""
        return f"[{self.heading}] {self.text}" if self.heading else self.text


def interactive_candidates(session: WebDriverSession, scope_xpath: str | None = None) -> list[ElementCandidate]:
    """操作できる要素を、画面の上から順に集める。"""
    return [_to_candidate(item) for item in _scan_items(session, "candidates", scope_xpath)]


def repeated_groups(session: WebDriverSession, scope_xpath: str | None = None) -> list[ElementGroup]:
    """同じ形で繰り返し並ぶ要素のまとまりを集める。項目の内側の繰り返しは出さず、外側だけを出す。"""
    return [_to_group(item) for item in _scan_items(session, "groups", scope_xpath)]


def text_chunks(session: WebDriverSession, scope_xpath: str | None = None) -> list[TextChunk]:
    """文字の塊を、見出しを付けて集める。"""
    return [_to_chunk(item) for item in _scan_items(session, "chunks", scope_xpath)]


def page_text(
    session: WebDriverSession,
    scope_xpath: str | None = None,
    *,
    max_chars: int = DEFAULT_PAGE_TEXT_MAX_CHARS,
) -> str:
    """見えている文字を、空白を畳んで返す。`max_chars` を超えた分は切る。"""
    result = _scan(session, "text", scope_xpath, page_text=max_chars)
    text = result.get("text")
    if not isinstance(text, str):
        raise DomScanError(f"page_text の結果が不正です: {result!r}")
    return text[:max_chars]


def _scan(
    session: WebDriverSession,
    mode: str,
    scope_xpath: str | None,
    *,
    page_text: int = DEFAULT_PAGE_TEXT_MAX_CHARS,
) -> Mapping[str, Any]:
    limits = {
        "page_text": page_text,
        "candidate_text": _CANDIDATE_TEXT_MAX_CHARS,
        "max_candidates": _MAX_CANDIDATES,
        "max_groups": _MAX_GROUPS,
        "sample_count": _GROUP_SAMPLE_COUNT,
        "sample_text": _GROUP_SAMPLE_MAX_CHARS,
        "chunk_text": _CHUNK_TEXT_MAX_CHARS,
        "heading_text": _CHUNK_HEADING_MAX_CHARS,
        "max_chunks": _MAX_CHUNKS,
        "xpath_text": _XPATH_TEXT_MAX_CHARS,
        "select_options": _SELECT_OPTIONS_SAMPLE,
        "max_anchors": _MAX_ANCHOR_ANCESTORS,
        "heading_follow": _HEADING_FOLLOW_MAX,
        "near_label": _NEAR_LABEL_MAX_CHARS,
        "near_label_depth": _NEAR_LABEL_DEPTH,
        "max_elements": _MAX_SCAN_ELEMENTS,
    }
    result = session.driver.execute_script(DOM_SCAN_SCRIPT, mode, scope_xpath, limits, OVERLAY_ATTRIBUTE)
    if not isinstance(result, Mapping):
        raise DomScanError(f"画面の走査（{mode}）の結果が不正です: {result!r}")
    if result.get("error"):
        raise DomScanError(
            f"画面の走査（{mode}）に失敗しました: {result['error']}"
            f"（scope_xpath={scope_xpath!r}、{result.get('message', '')}）"
        )
    return result


def _scan_items(session: WebDriverSession, mode: str, scope_xpath: str | None) -> list[Mapping[str, Any]]:
    items = _scan(session, mode, scope_xpath).get("items")
    if not isinstance(items, list):
        raise DomScanError(f"画面の走査（{mode}）の結果が不正です: {items!r}")
    return items


def _field(item: Mapping[str, Any], key: str, convert: Callable[[Any], _T]) -> _T:
    try:
        return convert(item[key])
    except (KeyError, TypeError, ValueError) as e:
        raise DomScanError(f"画面の走査結果に {key!r} がありません: {item!r}") from e


def _optional_str(value: Any) -> str | None:
    return str(value) if value else None


def _to_candidate(item: Mapping[str, Any]) -> ElementCandidate:
    attributes = item.get("attributes") or {}
    return ElementCandidate(
        xpath=_field(item, "xpath", str),
        tag=_field(item, "tag", str),
        text=str(item.get("text") or ""),
        label=_optional_str(item.get("label")),
        attributes={str(k): str(v) for k, v in attributes.items()},
    )


def _to_group(item: Mapping[str, Any]) -> ElementGroup:
    return ElementGroup(
        item_xpath=_field(item, "item_xpath", str),
        count=_field(item, "count", int),
        sample_texts=tuple(str(t) for t in item.get("sample_texts") or ()),
    )


def _to_chunk(item: Mapping[str, Any]) -> TextChunk:
    return TextChunk(
        xpath=_field(item, "xpath", str),
        text=_field(item, "text", str),
        heading=_optional_str(item.get("heading")),
    )
