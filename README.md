# Hikari

マーケティング案件の営業、契約、制作、収支、分析、報告をローカルで検証するPythonプロジェクトです。製造業の見積依頼と教育事業の体験予約という2つの架空案件を別々のSQLiteデータベースで処理します。

## まず試す

Python 3.9以上と、標準ライブラリのSQLite、IANAタイムゾーンデータ（Asia/TokyoとUTC）が必要です。リポジトリのルートで実行します。

```sh
python3 -m unittest discover -v
python3 -m hikari.demo
python3 -m hikari.pipeline --out outputs/local
```

テストと上記デモは認証情報やネットワークを使いません。外部APIは架空の応答、メールは予約ドメインの宛先とローカルの受領記録を使います。データベースは終了時に破棄し、統合デモの成果物を `outputs/local/case-1` と `outputs/local/case-2` に保存します。再実行すると同名の検証ファイルを更新します。

| ファイル | 確認できる内容 |
|---|---|
| `dashboard.html` | ブラウザーで開ける社内用の経営月報。自社収支、案件の成果、稼働、営業と各台帳の根拠 |
| `internal.json` | 31タブごとの集計・参照、スキーマの指紋、対象月、版と変更履歴。社内用 |
| `brief.json` | 案件単位の資料生成用データ。日次は月末日、週次は末日までの7日間、月次は対象月全日。財務数値は月次のみ |

初期デモは1件／10セッションと9件／990セッションを合算し、月次CVRを1.00%と計算します。自社の実績キャッシュフロー25円、顧客の実績40円、基準との差額の推計10円を区別します。統合デモは30日分を使い、1社目は10件／1,000セッション、2社目は24件／800セッションです。保存した集計の指紋は同じ入力で再現できます。

## 実装

| 領域 | 主な入口と処理 |
|---|---|
| 共通処理 | [契約](hikari/contracts.py)、[24役の処理](hikari/agents.py)、[権限と予約](hikari/control.py)。対象、目的、許可列、入力版、操作内容、期限、停止状態を検査 |
| 経営管理 | [31タブ](hikari/tabs.json)、[型](hikari/schema.py)、[台帳](hikari/ledger.py)、[財務とKPI](hikari/metrics.py)。金額と率は十進数で計算し、欠損と分母ゼロを分離 |
| 案件と制作 | [契約と工程](hikari/pmo.py)、[素材と実験](hikari/creative.py)。引継ぎ、契約改訂、営業日、応答期限、要員別の空き、権利期限、固定割付、共有知見の撤回 |
| 営業 | [営業と受信](hikari/sales.py)。企業と通数を別集計。13分類、未返信、抑止、商談と入金を追跡。結果不明の操作は予算を保持し、再送せず照合 |
| 計画と分析 | [計画](hikari/planning.py)、[分析](hikari/analytics.py)。3シナリオ、5事業モデル、月次調査、施策、CRM同意、帰属、返金、IQR・MAD、改善の感応度 |
| 締めと報告 | [月次版と顧客別表示](hikari/reports.py)、[統合デモ](hikari/pipeline.py)。月次の同一入力を再利用し、重要な欠落、旧月混入、数値不一致、未承認の訂正を拒否 |
| 外部連携と復旧 | [接続部](hikari/connectors.py)、[運用](hikari/operations.py)。取得予算、期限、停止、バックアップ照合、隔離復元、有限回の予定処理、検証用の版切替と切戻し |

## ChatGPT広告の調査と企画

[ad_manager](.codex/agents/ad_manager.toml) はこのリポジトリで使うCodexの専門エージェントです。Codexでこのプロジェクトを開き、「ad_manager でChatGPT広告の出稿条件を調べて」と依頼すると、[公開情報をまとめた知見](knowledge/chatgpt-ads.md)を基に調査と企画案の作成を行えます。

## AI検索とアクセシビリティのWeb制作基準

[Web制作基準](knowledge/agent-ready-web.md)を、制作・LP・比較ページ・公開前監査の受入条件として使います。[web_ai_accessibility](.codex/agents/web_ai_accessibility.toml)はこの基準を使うCodexの専門エージェントです。たとえば「web_ai_accessibility でこのLPを監査して」と依頼できます。自然検索への到達性と、引用・推薦・成約の結果は分けて評価します。

## Search Console SEO 専任エージェント

[SEO運用基準](knowledge/seo-search-console.md) に従う専門エージェントです。Codex では [seo_search_console](.codex/agents/seo_search_console.toml)、Claude Code では [seo-search-console](.claude/agents/seo-search-console.md) を使えます。共通ルールを一箇所で管理します。これはプロジェクト内の専門エージェント定義であり、24役のPython実行エンジンに新しい役割・外部接続を追加するものではありません。

使い方: 対象サイトの Search Console の過去28日間のWeb検索データ（クエリ別、ページ別、可能であればクエリ×ページ別）と実質更新履歴、対象サイトURL・成果の定義を用意し、次のように依頼します。

> seo_search_console で添付のSearch Consoleデータを分析し、最優先1キーワードのページ改善案と月曜の週次改善を出して。実データにない数値は補わず、不明なことを明記して。

Claude Code ではエージェント名 seo-search-console を指定します。実行環境や接続、検索結果の取得可否により、一部の調査は未検証になります。公開や有料APIの新規接続・自動スケジュール登録は行いません。実データは公開リポジトリに保存しないでください。

## 編集可能な提案書・週報・月報

[資料生成](presentation/render.mjs)は追加のNode.js環境で動きます。検証にはNode.js 24と `@oai/artifact-tool` が利用できる環境を使用しました。Pythonのテストと月報には不要です。利用できる環境で次を実行すると、案件別にPowerPointと各ページのプレビューを生成できます。

```sh
node presentation/render.mjs outputs/local/case-1/brief.json outputs/local/case-1/slides
node presentation/render.mjs outputs/local/case-2/brief.json outputs/local/case-2/slides
```

生成用の入力は `brief.json` に限定します。[資料検査](hikari/deckcheck.py)はスライド数、数値、表、グラフ、埋め込み表、非表示データ、許可外の画像と外部参照を検査します。上記2業種の提案には検証用の仮説を含みます。個別企業に使う前に根拠、条件、価格、利用権を確認してください。

## 業務用の入出力

架空案件のデモと業務用の接続設定は分離しています。デモの実行だけで外部サービスに書き込むことはありません。

| 処理 | 実装と動作 |
|---|---|
| 報告 | [集計](hikari/reporting.py)が日本時間で対象期間を求めます。入力は日付と数値4列に限定し、欠測した項目は空欄にします。広告実費と手数料は別の金額です。 |
| 保存 | [PostgreSQL](hikari/postgres.py)が31台帳の月次版、集計の根拠、送信状態、停止履歴を保存します。異なる案件や過去の版を混ぜません。 |
| Google連携 | [実行窓口](hikari/live.py)と[送付処理](hikari/delivery.py)は同じ送信記録を使います。共有範囲、送信元、送付先、書き戻した値を照合し、送信結果が不明な場合は再試行を保留します。 |
| AIとサービス接続 | [アカウント照合とモデル選択](hikari/services.py)は役割と処理目的から推論先を選びます。利用枠と費用の予約が確認できる場合だけ外部推論を呼び出します。接続確認だけで広告配信や投稿は始まりません。 |
| 営業 | [候補の調査順](hikari/sales.py)は需要の裏付けと地域、業種から決めます。配信許可と停止リストは別途照合します。 |

業務用にはPythonに加えてPostgreSQL 16の `psql` と、OSユーザーを照合する専用のローカル接続が必要です。所有者専用ディレクトリ `private/` の下にソケット用の `run/` と権限600の `operations.json` を置きます。ポート番号は55432、DB名は `hikari_marketing` です。設定例のキーと架空の入力値は [報告処理のテスト](tests/test_reporting.py) にあります。接続資格はホストから処理ごとに渡します。

```sh
python3 -m hikari.live init
python3 -m hikari.live status
python3 -m hikari.live stop
```

停止後は所有者が原因と未確定の送信を調べ、再開時に `python3 -m hikari.live resume` を実行します。停止前の送信予約は自動復活しません。既に外部で受理されたメールや配信中の広告には別途対応が必要です。

通常のテストでは外部接続を使いません。PostgreSQLの結合テストは、空の専用テストDB `hikari_fixture` を用意して `HIKARI_FIXTURE_PG=1 python3 -m unittest discover -v` で実行します。このテストは専用DBの試験用テーブルを初期化します。運用データは入れないでください。

## 運用上の境界

- 24役はローカル関数として動作します。推論を加える場合は、ホストが認可した指示と推論関数を別途渡します。モデルの出力に実行権限はありません。
- 31台帳の内部記録と、共有する報告表の範囲を分けます。スプレッドシートには運用に必要な項目だけを投影し、原本と社内メモは共有対象から外します。
- GA4の日別セッション取得とGmail単一宛先送信用に、固定の接続先と分離した資格を使うアダプターがあります。デモから実接続へ切り替える設定はありません。実業務では信頼されたホスト側で対象アカウント、利用根拠、同意、契約、費用、制限、認証情報の管理と運用監視が必要です。APIの実行権限は環境ごとに検証します。
- SQLiteの監査連鎖はローカルの整合性検査用です。認証基盤や独立監査保管の機能は含みません。予定は明示的に読み出す方式です。常駐ジョブ、サーバー配備、広告媒体の実操作は行いません。
- 架空データの条件や金額は試験値です。実データ、連絡先、資格情報、生成物を公開リポジトリに追加しないでください。
