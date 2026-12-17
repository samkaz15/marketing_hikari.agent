# AIが読み取り、比較し、操作しやすいWeb制作基準

版: 1.0.0 / 一次資料確認: 2026-12-17（JST）  
対象: Web制作、LP、検索流入、比較コンテンツ、公開前監査。  
前提: **読める・検索に出られる・引用される・操作できる・成約するは別々の結果。** 技術要件の充足は掲載順位・推薦・売上を保証しない。

## 0. 案件ごとの進め方

|優先|内容|受入結果|
|---|---|---|
|P0|アクセシブルな操作、初期HTMLの主要情報、検索クローラー到達性、一次情報との一致|重要ページに不合格があれば公開判断を保留|
|P1|顧客の比較・検討を進めるページ、会社情報と更新責任者、検証・計測|事実、推計、仮説を分けてレビュー|
|P2|Markdown、llms.txt、API/OpenAPI、MCP|用途と利用者が確認できたものだけ追加|

Web企画・LP担当は対象・比較基準・利用導線を決め、案件監査はURL・証拠・結果を別途確認する。知見担当は再現可能な学びだけを蓄積する。P0/P1は案件の受入基準。例外は理由・代替対応・所有者を明記。P2は公開の必須条件にしない。

## 1. アクセシビリティの4点

1. **アイコン操作の名前**: HTML標準の button を使う。文字がないメニューは「メニューを開く」など目的を名前にし、開閉状態を aria-expanded と実表示で同期。通常のサイトナビは nav とリンクを使い、無理に ARIA の menu を付けない。
2. **入力項目のラベル**: 氏名、電話番号、メールなど、操作対象の入力には表示された label を置き、for と一意な id を一致させる。placeholder や name 属性はラベルの代わりにならない。関連する選択肢は fieldset/legend、エラーは対象項目と関連付ける。
3. **画像の alt**: 画像がその場所で伝える内容を短く書く。装飾や隣の本文と完全に重複する画像には空 alt。ボタン・リンクの唯一の画像なら見た目ではなく機能を名前にする。複雑な図表は本文の要約とHTML表も提供。キーワードを列挙しない。
4. **重要情報を画像に閉じ込めない**: 写真や図解は使ってよい。ただし価格、単位・条件、比較の結論、除外事項、CTAを画像のピクセルだけに置かない。見える本文やHTML表を正本にする。画像を消しても内容と次の行動が理解できる状態を合格とする。

~~~html
<button type="button" aria-label="メニューを開く"
        aria-expanded="false" aria-controls="site-navigation">
  <svg aria-hidden="true" focusable="false"><!-- アイコン --></svg>
</button>
<nav id="site-navigation" aria-label="主要ナビゲーション" hidden>
  <a href="/plans/">料金プラン</a>
</nav>
<label for="contact-email">メールアドレス</label>
<input id="contact-email" name="email" type="email" autocomplete="email">
<figure>
  <img src="/images/room.webp" alt="畳の客室から庭を望む窓辺">
  <figcaption>和室は定員4名。朝食の有無はプランによって異なります。</figcaption>
</figure>
~~~

上はマークアップ例。実装では開閉、名前（「開く／閉じる」）、状態、フォーカスを同期し、キーボードと読み上げで実際に試す。パーツの一部が合格しても WCAG 全体への適合を証明したことにはならない。

## 2. サーバーサイド生成／静的HTML

「サイドバー」ではなく「サーバーサイド」。SSR、静的生成（SSG）、WordPressのサーバー出力など、初回HTTP応答に主要な文字を含める。タグ名の優劣ではない。たとえば、空の div にJSで料金を読み込むより、最初から p の中に「Proプラン：月額49米ドル」と書いた方が、JSを実行しない取得経路でも読める。最初から文字が入った div でも読めるが、内容に合うHTML要素を使う。

- 必須の候補: 価格・通貨・税・請求単位、仕様、対象・対象外、根拠のある資格・認証、更新日、主要なリンク。動的価格なら条件・範囲・確認方法を初期HTMLに置き、見積額を装わない。
- 比較表は table / caption / th / scope を使い、単位と比較時点を明記。重要なリンクは意味のある文言を伴う a href にする。
- 主要テキスト、表、リンクの一致を元HTML、JSを無効にした画面、通常の描画結果で比較する。GoogleはJSを実行できる場合があるが、全てのクローラーや取得方式が実行するとは限らない。利用者とボットに別の情報を見せない。

## 3. 検索、学習、ユーザー操作を分けて管理

|経路|代表例|判断|
|---|---|---|
|自然検索・発見|Googlebot、OAI-SearchBot、Claude-SearchBot|対象にする公開ページが到達可能かを確認。許可は引用・順位の保証ではない|
|学習・別製品での利用|GPTBot、ClaudeBot、Google-Extended|検索とは別に所有者の意向を確認。Google-Extended は独立した巡回ボットではなく、一部のGoogle製品の学習・グラウンディングを制御するトークン。Google検索側の制御とは区別|
|ユーザー要求による取得・操作|ChatGPT-User、Claude-User|検索登録とは別。事業者によって robots.txt の扱いが異なる。ChatGPT-User に適用されない場合があるが、認証を回避できるという意味ではない|
|広告審査|OAI-AdsBot|出稿する場合のみ広告用LPの審査要件を別途確認。自然検索の検査とは分ける|

既存 robots.txt に一括上書きしない。対象のホストごとにルートでの取得、検索対象URLのHTTP 200、意図した canonical / noindex、XMLサイトマップ、内部リンク、CDN/WAFのログを確認。個別UAグループがワイルドカードの制限を継承すると仮定せず、例外をURL単位でテストする。UA文字列だけの確認は設定の予備検査であって、実ボット到達の証拠にはしない。非公開ページ・個人データは認証と権限制御で守る。

既存制限がない公開サイトで「ChatGPT検索は許可、OpenAI学習は拒否」を所有者が選んだ場合の最小例（汎用テンプレートではない）:

~~~text
User-agent: OAI-SearchBot
Allow: /

User-agent: GPTBot
Disallow: /

Sitemap: https://example.com/sitemap.xml
~~~

## 4. 推薦ではなく、選定に使える事実を用意する

- 先に質問を集める。「誰向けか」「選び方」「AとBの違い」「費用と条件」「どんな場合には向かないか」。比較・用途別ページは、資料と固有の検証結果がある質問から着手。件数や毎日投稿、文字数をノルマにしない。
- 各ページは冒頭で短く答える。判断基準、対象範囲、HTMLの比較表、両者の長所と制約、一次資料URL、確認日、運営主体・執筆者または確認者、利害関係、次のリンクを記載。独自性は同条件での調査や実測、一次データ、意思決定を助ける計算例で出す。架空の検証・受賞・レビューを使わない。
- 簡潔で固有の title / H1 / メタ説明、安定したURL、正しい公開日・更新日を使う。検索結果が同じ説明を表示するとは限らない。調査をやり直した日と本文を変えた日を分け、日付だけ新しくしない。FAQは読者のために設け、件数・文数や検索での特別表示を約束しない。
- 会社概要は「誰に何を提供する事業者か」を最初に一文で示す。公開可能な運営者名、連絡先、提供地域、サービス、価格・契約条件、根拠、よくある質問をHTMLでまとめる。著者の資格は事実のみ。顔写真やSNSは必要性と許可を確認。
- 料金・仕様などは一つの承認済みデータから公開ページを作るか、差分を監査。事実台帳の最小列は、対象ID、項目、値、単位、条件、一次出典、取得日、発効日、確認期限、版、責任者、公開可否。不明・失効・資料に記載なしを区別する。構造化データは実際に表示する内容と一致させ、検索AI専用の必須タグとして売らない。

## 5. Markdown、llms.txt、API、MCPの使い分け

- Markdown / llms.txt は既にある公開ドキュメントを見つけやすくする補助。llms.txt は提案仕様であり、Google検索は利用しないと明記。ChatGPT・Claudeの引用率向上も前提にしない。置くなら公開情報だけ、正本から生成し、有効な主要HTML・資料へのリンクを載せる。正本やサイトマップを置き換えない。
- APIは機械にデータや機能を提供する。OpenAPIはHTTP APIの仕様書。APIが必要になった時点で、操作・入力と出力・エラー・制限・認証・版・更新履歴・サンドボックスを整備。読み取りのみから始める。情報提供サイトにAPIは必須ではない。
- MCPは対応するAIクライアントに読み取り・操作機能を接続する仕組み。MCPサーバーの存在は検索発見や推薦のシグナルではない。書き込み機能は用途・権限・同意・監査記録を確認し、外部送信、支払い、予約・申込みを自動許可しない。

## 6. 公開前の合否と、公開後の効果測定

|検査|合格の証拠|
|---|---|
|操作|対象URLと画面幅、操作名・役割・状態、キーボード動作、フォームのラベルとエラー、画像の代わりとなる本文|
|取得|応答コードと初期HTML抜粋、主要情報の一致、対象クローラーの許可、サイトマップと正規URL、実ログは取れた場合のみ記録|
|編集|数字の条件と版、一次情報、作成・更新の責任者、利益相反、規制・個人情報に該当する場合の公開審査|
|計測|自然検索、AI回答からの参照、広告流入を分ける。指名／非指名、資料クリック、問い合わせ、確認済み成約を区別する|

案件レポートは「URL / 項目ID / P0〜P2 / 合格・不合格・未検証 / 証拠 / 修正案 / 所有者」。未検証を合格にしない。引用を調べるときは、同じ質問セット・地域・言語・検索モードで日時と回答を記録し、複数回計測。引用の有無、引用の正確さ、実流入、成果を別に数える。テスト群と比較群、または配信前後を設け、一度に複数施策を変えた場合は個々の因果効果を断定しない。

## 一次資料

- [W3C: 入力のラベル](https://www.w3.org/WAI/tutorials/forms/labels/) / [画像のalt判断](https://www.w3.org/WAI/tutorials/images/decision-tree/) / [ナビの開閉](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/)
- [Google: JavaScript SEO](https://developers.google.com/search/docs/crawling-indexing/javascript/javascript-seo-basics) / [生成AI検索のガイド](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide) / [Google-Extended](https://developers.google.com/crawling/docs/google-extended)
- [OpenAI: クローラー](https://developers.openai.com/api/docs/bots) / [ChatGPT検索](https://help.openai.com/en/articles/9237897-searching-the-web-with-chatgpt) / [広告LP](https://help.openai.com/en/articles/20001243-allowing-openai-web-crawlers-to-access-your-ad-landing-pages)
- [Anthropic: クローラー](https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler) / [llms.txt提案](https://llmstxt.org/)
- [OpenAPI仕様](https://spec.openapis.org/oas/latest.html) / [MCPの仕様と設計](https://modelcontextprotocol.io/docs/learn/architecture)
