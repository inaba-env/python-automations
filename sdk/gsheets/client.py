"""Google スプレッドシートを読み書きする。

サービスアカウントの鍵（JSON ファイル）で認証する。読み書きするスプレッドシートは、
鍵の `client_email` のアドレスに共有しておく。共有していないと 403 や 404 で止まる。

認証は、最初に API を呼んだときにする。`GSheetsClient` を作っただけでは通信しない。

Google の API が 429（呼び出しの回数の上限）や 5xx（Google 側の一時的な不具合）を返したときは、
待ってから呼び直す。待つ時間は 1 回ごとにほぼ倍にする。ほかのエラー（権限が無い・シートが無いなど）は、
呼び直しても直らないので、そのまま止める。
"""

import json
import logging
import random
import time
from collections.abc import Callable, Mapping, Sequence
from functools import wraps
from pathlib import Path
from typing import Any, Literal, TypeVar

import gspread
from google.oauth2.service_account import Credentials
from gspread.exceptions import APIError, WorksheetNotFound
from gspread.utils import ValueInputOption, rowcol_to_a1

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# 呼び直すと通ることがある HTTP ステータス。429 は回数の上限、5xx は Google 側の一時的な不具合
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 8

ValueInput = Literal["USER_ENTERED", "RAW"]

_F = TypeVar("_F", bound=Callable[..., Any])


def _retry_on_transient_error(func: _F) -> _F:
    """429・5xx の APIError のときに、待ってから呼び直す。

    `MAX_ATTEMPTS` 回呼んでも通らなければ、最後の APIError をそのまま上げる。
    """

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return func(*args, **kwargs)
            except APIError as e:
                status_code = e.response.status_code
                if status_code not in RETRYABLE_STATUS_CODES or attempt == MAX_ATTEMPTS:
                    raise

                # 同時に動く処理が同じ時刻に呼び直さないよう、0〜1 秒をばらつかせる
                wait = 2 ** (attempt - 1) + random.uniform(0, 1)
                logger.warning(
                    "Google スプレッドシートの API が HTTP %s を返しました。%.1f 秒後に呼び直します（%d/%d 回目）",
                    status_code,
                    wait,
                    attempt,
                    MAX_ATTEMPTS,
                )
                time.sleep(wait)

        raise AssertionError("ここには来ない")

    return wrapper  # type: ignore[return-value]


class GSheetsClient:
    """サービスアカウントの鍵で認証し、スプレッドシートを読み書きする。

    ブック（`gspread.Spreadsheet`）とシート（`gspread.Worksheet`）は gspread のものをそのまま返す。
    範囲は A1 記法で書く（`"A1:C10"`。複数のシートにまたがるときは `"シート名!A1:C10"`）。
    """

    def __init__(self, key_file: Path) -> None:
        """鍵のファイルを読む。認証はまだしない。

        Args:
            key_file: サービスアカウントの鍵（JSON ファイル）のパス。
                鍵はリポジトリの外に置き、パスを業務フォルダの `.env` に書く
        """
        if not key_file.exists():
            raise FileNotFoundError(f"サービスアカウントの鍵がありません: {key_file}")

        self._key_info: dict[str, Any] = json.loads(key_file.read_text(encoding="utf-8"))
        self._client: gspread.Client | None = None

    @property
    def client_email(self) -> str:
        """スプレッドシートを共有する相手（サービスアカウント）のアドレス。"""
        return str(self._key_info.get("client_email", ""))

    @property
    def client(self) -> gspread.Client:
        """認証済みの gspread のクライアント。初めて使うときに認証する。"""
        if self._client is None:
            credentials = Credentials.from_service_account_info(self._key_info, scopes=SCOPES)
            self._client = gspread.authorize(credentials)
            logger.debug("%s で認証しました", self.client_email)

        return self._client

    # -- ブックとシート ---------------------------------------------------

    @_retry_on_transient_error
    def open_by_key(self, key: str) -> gspread.Spreadsheet:
        """スプレッドシートのキー（URL の /d/ と /edit の間）でブックを開く。"""
        return self.client.open_by_key(key)

    @_retry_on_transient_error
    def worksheet(self, book: gspread.Spreadsheet, name: str) -> gspread.Worksheet:
        """名前でシートを取る。無ければ `gspread.exceptions.WorksheetNotFound` で止まる。"""
        return book.worksheet(name)

    def get_or_create_worksheet(
        self, book: gspread.Spreadsheet, name: str, rows: int = 1000, cols: int = 26
    ) -> gspread.Worksheet:
        """名前でシートを取る。無ければ `rows` 行 `cols` 列で作る。"""
        # 呼び直しは worksheet と _add_worksheet がする。ここでも呼び直すと、回数が掛け算になる
        try:
            return self.worksheet(book, name)
        except WorksheetNotFound:
            return self._add_worksheet(book, name, rows, cols)

    @_retry_on_transient_error
    def _add_worksheet(
        self, book: gspread.Spreadsheet, name: str, rows: int, cols: int
    ) -> gspread.Worksheet:
        return book.add_worksheet(title=name, rows=rows, cols=cols)

    # -- 読む -------------------------------------------------------------

    @_retry_on_transient_error
    def get_all_values(self, sheet: gspread.Worksheet) -> list[list[str]]:
        """シートの値をすべて、表示されている文字列の 2 次元のリストで返す。"""
        return sheet.get_all_values()

    @_retry_on_transient_error
    def get_all_records(self, sheet: gspread.Worksheet) -> list[dict[str, Any]]:
        """1 行目を見出しにして、2 行目からを 1 行 1 つの dict で返す。

        見出しが重なっていると止まる。数字に見える値は数値になる。
        """
        return sheet.get_all_records()

    @_retry_on_transient_error
    def get_values(self, sheet: gspread.Worksheet, range_name: str) -> list[list[str]]:
        """範囲の値を、表示されている文字列の 2 次元のリストで返す。"""
        return sheet.get_values(range_name)

    @_retry_on_transient_error
    def values_batch_get(
        self, book: gspread.Spreadsheet, ranges: Sequence[str]
    ) -> list[list[list[str]]]:
        """ブックの複数の範囲を、1 回の呼び出しでまとめて読む。

        範囲はシート名付き（`"予実!A1:C10"`）で、別のシートの範囲を混ぜてよい。
        `ranges` と同じ順で、範囲ごとの 2 次元のリストを返す。値の無い範囲は空のリストになる。
        範囲ごとに `get_values` を呼ぶと、回数の上限（429）に当たりやすいため、まとめて読む。
        """
        response = book.values_batch_get(list(ranges))
        return [value_range.get("values", []) for value_range in response["valueRanges"]]

    # -- 書く -------------------------------------------------------------

    @_retry_on_transient_error
    def update(
        self,
        sheet: gspread.Worksheet,
        range_name: str,
        values: Sequence[Sequence[Any]],
        *,
        value_input_option: ValueInput = "USER_ENTERED",
    ) -> None:
        """範囲の左上から、2 次元のリストの値を書く。

        `value_input_option` が `"USER_ENTERED"` だと、画面で打ち込んだときと同じに読む
        （`"2026/12/01"` は日付、`"=SUM(A1:A3)"` は数式になる）。`"RAW"` だと文字列のまま書く。
        シートの行・列の数を超える範囲には書けない。
        """
        sheet.update(values, range_name, value_input_option=ValueInputOption(value_input_option))

    @_retry_on_transient_error
    def append_rows(
        self,
        sheet: gspread.Worksheet,
        rows: Sequence[Sequence[Any]],
        *,
        value_input_option: ValueInput = "USER_ENTERED",
    ) -> None:
        """表の下に行を足す。シートの行が足りなければ増やす。"""
        sheet.append_rows(rows, value_input_option=ValueInputOption(value_input_option))

    @_retry_on_transient_error
    def values_batch_update(
        self,
        book: gspread.Spreadsheet,
        data: Sequence[Mapping[str, Any]],
        *,
        value_input_option: ValueInput = "USER_ENTERED",
    ) -> None:
        """ブックの複数の範囲に、1 回の呼び出しでまとめて書く。

        `data` は `{"range": "予実!B16", "values": [[...]]}` のリスト。
        範囲はシート名付きで、別のシートの範囲を混ぜてよい。
        """
        book.values_batch_update(
            {"valueInputOption": value_input_option, "data": list(data)}
        )

    @_retry_on_transient_error
    def batch_clear(self, sheet: gspread.Worksheet, ranges: Sequence[str]) -> None:
        """範囲の値を消す。書式は残る。"""
        sheet.batch_clear(list(ranges))

    def clear_all(self, sheet: gspread.Worksheet) -> None:
        """シートの値をすべて消す。書式は残る。"""
        # 手で広げたシートも消し残さないよう、今の行・列の数から範囲を作る
        last_cell = rowcol_to_a1(sheet.row_count, sheet.col_count)
        self.batch_clear(sheet, [f"A1:{last_cell}"])
