# XPath の集め方

業務で操作する画面の XPath は、`sdk.webdriver.scan` で画面から集める。手で開いてログインした Chrome につなぐので、ログインが要る画面でも、ログインしたまま調べられる。

集めた XPath は、その業務の `constants.py` に書く（[コードの書き方.md](コードの書き方.md#constantspy)）。

## 手順

### 1. 調べる用の Chrome を起動する

ターミナルで次を実行する。普段使いの Chrome とは別の窓が開く。

```bash
open -na "Google Chrome" --args --remote-debugging-port=9222 --user-data-dir="$HOME/.chrome-automation"
```

- `--user-data-dir` で、普段使いとは別のプロファイルにする。Chrome は、普段使いのプロファイルではデバッグ用のポートを開かない
- このプロファイルは消さずに使い回す。ログインの状態が残るので、次からはログインし直さずに済むことが多い

### 2. 手でログインして、調べたい画面を開く

二段階認証・画像認証があっても、手で通せばよい。

### 3. Claude に頼む

次のように頼む。`〇〇` は画面に合わせて書き換える。

```text
docs/XPathの集め方.md に沿って、起動済みの Chrome の「〇〇」のタブを走査して、XPath を集めて。
欲しいのは次の要素:
- 検索条件の「〇〇」の入力欄と、検索ボタン
- 検索結果の一覧の行と、各行の「〇〇」「〇〇」の値
- 次のページへ進むリンク
画面の操作（クリック・入力・登録）はしないで。集めた XPath は 20261201_〇〇/constants.py に書いて。
```

- 欲しい要素は、画面に出ている文字（項目名・ボタンの文字）で書く。Claude は走査の結果のラベル・文字と突き合わせて選ぶ
- 何画面も調べるときは、1 画面ずつ自分で画面を移ってから頼む。Claude が画面を移ると、お客様のシステムで意図しない操作をすることがある

## Claude が実行するコマンド

```bash
.venv/bin/python -m sdk.webdriver.scan --tab 〇〇
```

| 引数 | 意味 |
|---|---|
| `--tab` | URL かタイトルにこの文字を含むタブを走査する。省略すると最初のタブ |
| `--mode` | `candidates`（操作できる要素）・`groups`（繰り返し並ぶ行など）・`chunks`（表の値・dl の値などの文字と、その見出し）・`text`（見えている文字）・`all`（既定） |
| `--scope` | この XPath の要素の内側だけを走査する。返る XPath はその要素からの相対（`.//` 始まり） |
| `--url` | 走査の前にこの URL を開く |
| `--address` | Chrome のデバッグ用の宛先。既定は `127.0.0.1:9222` |

- 出力は 1 要素 1 行で、XPath と説明をタブ文字で区切る。説明はタグ・ラベル・文字・属性
- 出す XPath は、その画面で要素 1 つだけに一致することを確かめたもの。id・ラベルの文字・name などを優先し、`/html/body/div[3]/...` のような絶対パスは作らない（規則は `sdk/webdriver/dom_scan.py` の冒頭）
- 走査は画面の要素を読むだけで、クリックや入力はしない
- コマンドが終わっても Chrome は閉じない。つなぎを切るだけ

## 業務のコードから使うとき

`interactive_candidates`・`repeated_groups`・`text_chunks`・`page_text` は `sdk.webdriver` から import でき、引数に `WebDriverSession` を渡す。起動済みの Chrome につなぐときは `WebDriverSession(debugger_address="127.0.0.1:9222")` で作る。

## 終わったら

調べる用の Chrome を閉じる。ポートが開いている間は、同じ PC のほかのプログラムからも、その Chrome をログインしたまま操作できてしまう。
