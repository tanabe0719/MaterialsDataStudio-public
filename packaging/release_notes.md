# Materials Data Studio v{{VERSION}}

[English README](https://github.com/{{REPOSITORY}}/blob/main/README.md) · [日本語README](https://github.com/{{REPOSITORY}}/blob/main/README_ja.md)

## English

**Windows 11 x64 / Windows 10 x64 · Unsigned installer.** Close MDS and run the newer Setup to upgrade. Settings, saved sessions and external databases are retained. Python and .NET are not required. Installed copies now support startup checks and in-app updates, with confirmation before downloading and restarting.

**[Download Setup](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/MaterialsDataStudio-v{{VERSION}}-Setup.exe)** · **[Download COD database](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/COD-Inorganic-2026-07.zip)** · [Offline manuals](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/MaterialsDataStudio-v{{VERSION}}-Manuals.zip) · [SHA-256 checksums](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/{{CHECKSUMS}})

{{DESKTOP_EN}}

### Changes in v{{VERSION}}

Windows and Linux

- Click the eye next to a dataset to hide it. Click the crossed-out eye to show it again. The gray row identifies the editing target. The two eye icons above the list show or hide all datasets.
- In Materials Analysis and the diffraction windows, choose **Rectangle zoom** and drag across a region. Click the button again to return to panning. **Auto range** resets both axes. **Autoscale Y** fits the vertical range to data within the current horizontal interval.
- In XRD, editing **Wavelength** switches the preset to **Custom**. Selecting a preset restores its wavelength. The main and residual plots follow the same horizontal direction when you invert the axis.
- Fixed reversed-axis rendering on Windows. Improved menu spacing, text selection contrast and section icons. Updated the optional Graph Editor MCP PDF reader and verified PDF bookmarks.

**Session compatibility.** Sessions saved with v0.15.2 or newer require a version that supports this format. Keep original copies when working with versions before v0.15.2.

### In-app updates and installation

- At startup, a newer installed-Windows release opens an update offer with release notes. Choose Download update, then Restart and update. Save confirmations are respected; running analyses/procedures and other MDS instances must be closed before applying.
- Select Do not check for updates at startup to disable startup requests; Help → Check for updates at startup restores them. Check for updates from Welcome or the Help menu in Materials Analysis and Graph Editor. Each route displays release notes and links to the exact GitHub release.
- Versions before 0.15.0 must first install this Setup manually. Source/portable copies also require Setup for in-app updates. Settings, sessions and external DBs are retained. Downloads can be cancelled and retried; no measurement data or credentials are sent. No silent apply-on-startup.
- Retains the dependency security fixes from v0.14.8 and ships matching source and license notices.
- Existing scientific analysis features remain available in the updated workspaces.
- Setup is **unsigned**: compare its SHA-256 with `{{CHECKSUMS}}`. A checksum verifies content, not publisher identity. Source code ZIPs and `.nupkg` are not installers. Legacy portable users should install once with Setup.
- COD is optional: import its ZIP through **XRD → Open Phase Search–Match → Reference Databases… → Install / Import ZIP…**. COD data are unchanged; retain CC BY 4.0 attribution.
- **MP database ZIPs are not distributed**, pending the pre-redistribution contact described in MP Terms. Lawfully obtained local MP indexes remain supported. This notice supersedes older MP download instructions.

### Other assets

| Asset | Purpose |
|---|---|
| `...linux-x86_64.tar.gz` | Linux x86_64 app, when included. Extract the archive and run `./MaterialsDataStudio` |
| `...ApplicationSource.zip` | Matching MDS source, build scripts and synthetic test fixtures |
| `...CorrespondingSources.zip` | Exact upstream sources, including LGPL/MPL components |
| `...Manuals.zip` | Offline English/Japanese application and Graph Editor manuals and guides |
| `...full.nupkg`, `releases.win.json` | Complete Velopack package/feed; for the confirmed in-app update flow |
| `REFERENCE_DATABASE_NOTICES*.txt` | Database sources, licenses and attribution |
| `{{CHECKSUMS}}` | Asset inventory and SHA-256 verification |
| `...SourceArchive-01.zip` | Source ZIPs for previous versions, grouped in a single download |

MDS application code is MIT; dependencies and data retain their own licenses. MDS Match Score does not prove phase identity. [Installation details](https://github.com/{{REPOSITORY}}/blob/main/docs/installation.md).

## 日本語

**Windows 11 x64 / Windows 10 x64対応・未署名インストーラ。** MDSを終了して新しいSetupを実行すると更新できます。設定・保存したセッション・外部DBは保持します。Pythonと.NETは不要です。導入版では起動時の確認とソフト内更新を利用でき、ダウンロード・再起動の前に確認します。

**[Setupをダウンロード](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/MaterialsDataStudio-v{{VERSION}}-Setup.exe)** · **[CODのDBをダウンロード](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/COD-Inorganic-2026-07.zip)** · [オフラインマニュアル](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/MaterialsDataStudio-v{{VERSION}}-Manuals.zip) · [SHA-256一覧](https://github.com/{{REPOSITORY}}/releases/download/v{{VERSION}}/{{CHECKSUMS}})

{{DESKTOP_JA}}

### v{{VERSION}}の変更点

Windows・Linux版

- データ名の左にある目のアイコンを押すと非表示になり、斜線付きの目を押すと再表示されます。灰色の行は編集対象です。一覧上部の目のアイコンで全表示・全非表示を切り替えます。
- 材料解析や回折解析のグラフでは、**矩形拡大** を選び、見たい範囲をドラッグします。もう一度押すと移動操作に戻ります。**自動範囲** は両軸を、**縦軸のみ自動調整** は現在の横軸範囲に含まれるデータに合わせて縦軸を調整します。
- XRDで波長を手入力するとプリセットが **Custom** に切り替わります。プリセットを選び直すとその波長に戻ります。横軸を反転すると残差グラフも同じ向きになります。
- Windows版で軸反転時の描画を修正しました。メニューの間隔、選択文字の配色、見出しのアイコンを改善しました。任意機能のGraph Editor MCPではPDF読み込みライブラリを更新し、しおりの出力を確認しました。

**セッションの互換性。** v0.15.2以降で保存したセッションは、この形式に対応する版で開いてください。v0.15.2より前の版を併用する場合は、元ファイルを保管してください。

### ソフト内更新と導入

- Windows導入版では起動時に新しい版があれば、リリースノート付きの更新案内を表示します。更新をダウンロード → 再起動して更新と進みます。保存確認のキャンセルは尊重し、解析・プロシージャの実行中や他のMDS起動中は適用しません。
- 今後は起動時にアップデートを確認しない、で起動時の通信を無効にし、Help → 起動時にアップデートを確認で再び有効にできます。Welcome画面、材料解析・Graph EditorのHelpメニューからアップデートを確認できます。どの経路でもリリースノートと該当版のGitHubページを表示します。
- 0.15.0より前の版からは、最初にこのSetupで手動更新してください。ソース版・portable版も導入が必要です。設定・セッション・外部DBは保持し、ダウンロードはキャンセルして再試行できます。測定データや資格情報を送信せず、起動時の自動適用も行いません。
- v0.14.8の依存ライブラリ修正を維持し、対応するソースと告知を収録します。
- 新しいワークスペースでも既存の解析機能を利用できます。
- Setupは**未署名**です。`{{CHECKSUMS}}` とSHA-256を照合してください。hashは内容の照合用で、発行者の本人確認ではありません。Source code ZIPと `.nupkg` は通常のインストーラではありません。旧portable利用者はSetupで一度導入してください。
- CODは任意です。ZIPを **XRD → Open Phase Search–Match → Reference Databases… → Install / Import ZIP…** から導入します。DB本体は変更せず、CC BY 4.0の出典表示を保持しています。
- **MPのDB ZIPは配布しません。** 規約にある再配布前の連絡を行うまで保留します。適法に入手したローカルMP索引の読込機能は維持します。旧MPダウンロード案内より、この説明を優先してください。

### その他のAssets

| ファイル | 用途 |
|---|---|
| `...linux-x86_64.tar.gz` | 掲載時は、アーカイブを展開してLinux x86_64版を `./MaterialsDataStudio` で起動 |
| `...ApplicationSource.zip` | 対応するMDSソース、ビルド手順、合成テストファイル |
| `...CorrespondingSources.zip` | LGPL/MPL対象を含む、版を固定した公式ソース |
| `...Manuals.zip` | 日英のアプリ・Graph Editorマニュアルとガイド |
| `...full.nupkg`, `releases.win.json` | Velopackのfull更新パッケージとfeed。確認後のソフト内更新用 |
| `REFERENCE_DATABASE_NOTICES*.txt` | DBの出典・ライセンス・帰属表示 |
| `{{CHECKSUMS}}` | 配布一覧とSHA-256 |
| `...SourceArchive-01.zip` | 旧版のMDS・対応ソースのZIPをまとめたアーカイブ |

MDS自作部分はMITで、外部依存とデータには個別条件が適用されます。MDS Match Scoreだけで相の存在を確定しないでください。[詳しい導入手順](https://github.com/{{REPOSITORY}}/blob/main/docs/installation_ja.md)。
