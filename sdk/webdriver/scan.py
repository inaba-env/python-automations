"""起動済みの Chrome に開いている画面を走査し、要素と XPath を標準出力に出すコマンド。

手でログインした画面の XPath を、ログインしたまま調べるために使う。Chrome は閉じない。
使い方は docs/XPathの集め方.md。

    .venv/bin/python -m sdk.webdriver.scan --tab 一覧
"""

import argparse
import sys

from .dom_scan import interactive_candidates, page_text, repeated_groups, text_chunks
from .driver import WebDriverSession

DEFAULT_ADDRESS = "127.0.0.1:9222"
MODES = ("candidates", "groups", "chunks", "text")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="起動済みの Chrome の画面から、要素と XPath を集める")
    parser.add_argument("--address", default=DEFAULT_ADDRESS, help=f"Chrome のデバッグ用の宛先（既定 {DEFAULT_ADDRESS}）")
    parser.add_argument("--tab", help="走査するタブ。URL かタイトルにこの文字を含むタブを選ぶ。省略すると最初のタブ")
    parser.add_argument("--url", help="走査の前にこの URL を開く")
    parser.add_argument("--scope", help="この XPath の要素の内側だけを走査する")
    parser.add_argument(
        "--mode",
        choices=(*MODES, "all"),
        default="all",
        help="candidates=操作できる要素 / groups=繰り返し / chunks=文字の塊 / text=見えている文字（既定 all）",
    )
    return parser.parse_args(argv)


def select_tab(session: WebDriverSession, keyword: str | None) -> None:
    """タブの一覧を出し、`keyword` を URL かタイトルに含むタブに切り替える。"""
    driver = session.driver
    matched = None
    print("# タブ")
    for handle in driver.window_handles:
        driver.switch_to.window(handle)
        title, url = driver.title, driver.current_url
        print(f"- {title} | {url}")
        if keyword and matched is None and (keyword in url or keyword in title):
            matched = handle
    if keyword and matched is None:
        sys.exit(f"--tab {keyword!r} を URL かタイトルに含むタブがありません")
    driver.switch_to.window(matched or driver.window_handles[0])


def print_scan(session: WebDriverSession, mode: str, scope: str | None) -> None:
    if mode in ("all", "candidates"):
        print("\n# 操作できる要素")
        for c in interactive_candidates(session, scope):
            print(f"{c.xpath}\t{c.describe()}")
    if mode in ("all", "groups"):
        print("\n# 繰り返し（i 件目は (XPath)[i]）")
        for g in repeated_groups(session, scope):
            print(f"{g.item_xpath}\t{g.describe()}")
    if mode in ("all", "chunks"):
        print("\n# 文字の塊")
        for t in text_chunks(session, scope):
            print(f"{t.xpath}\t{t.describe()}")
    if mode in ("all", "text"):
        print("\n# 見えている文字")
        print(page_text(session, scope))


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    # quit は、つないだ Chrome を閉じずに、つなぎだけを切る
    with WebDriverSession(debugger_address=args.address) as session:
        select_tab(session, args.tab)
        if args.url:
            session.get(args.url)
        print(f"\n# 走査した画面: {session.driver.title} | {session.current_url}")
        print_scan(session, args.mode, args.scope)


if __name__ == "__main__":
    main()
