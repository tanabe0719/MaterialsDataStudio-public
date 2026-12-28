# MDS typography / 文字の共通規則

The source of truth for desktop UI text is `ui/typography.py`. Use the Component Gallery to check styles. Geometry, plotting, typesetting and scientific output are independent.

## 役割と強調

- 通常文字と入力値は10 pt。項目名、タブ、通常ボタン、表は9.5 pt。補助説明とステータスは9 pt。通常400、見出し・主要操作600。通常画面では9 pt未満にしない。
- 折りたたみと固定見出しは10 pt・600・本文色。開閉は矢印の向きで示す。見出し行は標準30 px、アイコンは14 / 16 px、間隔4 / 6 pxを目安とし、文字が大きいときは高さを確保する。
- 項目名は中間色、値は本文色、補足は補助色。タブの選択は本文色とブランド色の下線で示す。選択行とホバーで文字サイズや太さを変えない。操作リンクと状態表示以外の青文字を避ける。
- WindowsはSegoe UI Variable、Segoe UI、Yu Gothic UI。ログはCascadia Mono、Consolas。macOSとLinuxはシステム書体と等幅書体。追加フォントを同梱しない。表示密度は余白で調整する。
- 数値入力、表の数値、座標、進捗には等幅数字を使う。表の値・誤差・上下限は右揃え、名前は左揃え。長い数値はツールチップなどで確認可能にする。表示桁数を保存精度に適用しない。
- 英語は原則sentence case。固有名詞、化学式、単位、略号、外部ソフト固有の名称を保つ。翻訳対象のラベルとユーザーのデータを区別する。

## Implementation and review

Use standard Qt controls and semantic roles via `apply_typography`. Do not add local font declarations, inline bold markup or point-size overrides. Explicit user-controlled formats, mathematical notation, scientific plots and artwork are separate. The native Apple UI uses system text styles and monospaced digits, without forcing Windows fonts or sizes.

Run `python scripts/check_typography.py` and `python -m scripts.component_gallery`. Compare real windows with synthetic data in English and Japanese, light and dark, all densities and 100, 125, 150, 175 and 200% scaling. Inspect minimum widths, tab labels, disabled controls, keyboard focus, subscripts, superscripts, Greek, Å, μ and Ω. Verify result values and no changes in publication output. Keep captures local.
