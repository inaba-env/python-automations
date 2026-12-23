# sdk の決まり

`sdk/` は、2 つ以上の業務で使う部品の置き場。業務フォルダからは `from sdk.webdriver import WebDriverSession` のように import する。

## 置くもの・置かないもの

- 置くのは、2 つ以上の業務で使う部品だけ。1 つの業務でしか使わないものは、その業務の `components/` に置く
- 業務に固有の値（URL・XPath・列名）は置かない
- 新しい部品が要るライブラリは、ルートの `pyproject.toml` の `dependencies` に足す

## 変えるときに守ること

- 引数を変えたり消したりしない。足すだけにする。古い業務フォルダも同じ sdk を使っており、変えると動かなくなるため
- 業務フォルダの使い方を壊す変更がどうしても要るときは、新しい関数・クラスとして足す

## WebDriverSession

- 要素は既定で XPath で指定する
- 操作のメソッド（`click`・`send_keys`・`get_text` など）は、要素が現れるまで待ってから操作する。業務側で `time.sleep` を入れて待たない

## GSheetsClient

Google スプレッドシートを読み書きする（`from sdk.gsheets import GSheetsClient`）。Google の API が 429（呼び出しの回数の上限）や 5xx を返したときは、待ってから呼び直す。

### 使う前に用意すること

1. Google Cloud でサービスアカウントを作り、Google Sheets API と Google Drive API を有効にする
2. サービスアカウントの鍵（JSON ファイル）を作って、リポジトリの外に置く。鍵があれば誰でもそのアカウントとして読み書きできるので、git に入れない
3. 読み書きするスプレッドシートを、鍵の `client_email` のアドレスに「編集者」で共有する。共有していないと 403 や 404 で止まる
4. 業務フォルダの `.env` に、鍵のパスとスプレッドシートのキー（URL の `/d/` と `/edit` の間）を書く

### 使い方

```python
from pathlib import Path

from sdk.env import require_env
from sdk.gsheets import GSheetsClient

gsheets = GSheetsClient(Path(require_env("GOOGLE_SERVICE_ACCOUNT_KEY_FILE")))
book = gsheets.open_by_key(require_env("SPREADSHEET_KEY"))
sheet = gsheets.worksheet(book, "売上")

rows = gsheets.get_all_values(sheet)
gsheets.append_rows(sheet, [["2026/12/01", "A 社", 12000]])
```

- 範囲は A1 記法で書く。複数のシートにまたがるときは `"シート名!A1:C10"`
- 書くときは、既定で画面に打ち込んだときと同じに読む（`"2026/12/01"` は日付、`"=SUM(A1:A3)"` は数式）。文字列のまま書くときは `value_input_option="RAW"`
- 何か所も読み書きするときは、`values_batch_get`・`values_batch_update` で 1 回にまとめる。1 か所ずつ呼ぶと、回数の上限に当たりやすい
- 書式を変える・シートを複製するなど、ここに無い操作は、`gsheets.client`（gspread のクライアント）やブック・シートのメソッドを直接使う。その操作は呼び直しをしない
