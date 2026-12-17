# ChatGPT広告の知見

初回確認日 2026年12月17日（日本時間）

## 指定記事から採用した考え方

出典は IntelligentBrand.ai の [What Are ChatGPT Ads? How They Work, Specs and Costs](https://intelligentbrand.ai/chatgpt-ads/what-are-chatgpt-ads)（記事の更新表記は2026年12月）。広告運用を提供する企業による解説で、比較や運用効果に関する記述は第三者の見解として扱う。

- 旅行者がChatGPTに相談し、候補を比較している段階を想定する。広告では、比較中の条件を確認できるページなど、旅行者が次に必要とする情報を示す。
- 広告グループは、同じ訴求や遷移先で案内できる相談場面ごとに分ける。コンテキストヒントには、施設が実際に提供するもの、対象者の要望、役立つ場面を自然な言葉で記述する。
- 相談場面と、広告の見出し・画像・ランディングページを揃える。短い試験配信を設計し、配信量に加えて、予約につながる行動まで追えるかを確かめる。
- 記事にある米国の最低日予算25ドルはUSD建ての例。日本円の条件は公式の通貨別表を参照する。同記事は旧入札の終了を2027年1月1日と案内している。公式の入札ガイドは、既存のコンバージョンキャンペーンのMax Bidと既存のクリックキャンペーンのMax CPCを2027年1月4日の週に終了予定と記載している。広い意味での「手動入札の終了」とは扱わず、対象と時期を再確認する。

## 初回に確認したOpenAI公式情報

| 項目 | 確認事項 | 一次資料 |
| --- | --- | --- |
| 提供国 | 日本はAds Managerのセルフサービス提供対象。アカウントの利用条件は広告主兼請求先の法人所在地が基準。旅行者の居住国を対象にできるかは、配信先の設定と利用条件を別途確認する。 | [国別の提供状況](https://help.openai.com/ja-jp/articles/20001245-ads-manager-availability-by-country)、[キャンペーン設定](https://help.openai.com/en/articles/20001210-creating-campaigns-for-chatgpt-ads) |
| 掲載とマッチング | 広告は回答と分離され、広告であることが表示される。広告主が自然回答の順位や内容を変えることはできない。コンテキストヒントは関連性を伝える補助情報で、配信先を制限したり掲載を確約したりする設定には使えない。 | [広告とプライバシー](https://help.openai.com/en/articles/20001047-ads-and-privacy-controls-in-chatgpt)、[ヒントの書き方](https://help.openai.com/en/articles/20001521-writing-context-hints-for-chatgpt-ads) |
| 素材 | 見出しは最大50文字、説明文は最大100文字。推奨画像は正方形が1200×1200px、横長が1200×675px。横長形式は段階提供。カルーセルは正方形画像4〜6枚と、共通の遷移先を使う。 | [広告主向け概要](https://help.openai.com/en/articles/20001207-chatgpt-ads-overview-for-advertisers) |
| 予算と入札 | JPY建てのキャンペーン最低日予算は2,500円。表示目的はCPM、クリック目的はCPC。コンバージョン目的でも成果1件ごとの請求とは限らず、選べる課金方式と入札は対象アカウントで確認する。Target CPCとTarget CPAは平均コストの目標値。 | [キャンペーン設定](https://help.openai.com/en/articles/20001210-creating-campaigns-for-chatgpt-ads)、[入札と課金方式](https://help.openai.com/en/articles/20001634-bidding-strategies-and-pricing-for-chatgpt-ads) |
| 進捗と計測 | 表示・クリック・広告実費の更新時刻は異なる。成果はOpenAI PixelやConversions APIで計測できる。両方で同じイベントを送る設計ではイベントIDを揃えて重複排除する。実際の予約数・売上と比較する際は期間、時刻基準、帰属条件を揃える。 | [配信レポート](https://help.openai.com/en/articles/20001214-measuring-campaign-performance-in-ads-manager)、[コンバージョン計測](https://help.openai.com/en/articles/20001409-measuring-conversions-for-chatgpt-ads)、[広告APIのレポート仕様](https://developers.openai.com/ads/reporting) |
| 審査とルール | 広告素材とリンク先の両方を確認する。2026年12月のv1.8では、オンボーディング時のInstagram URLを不可とする変更が明記された。 | [広告ポリシーと変更履歴](https://openai.com/policies/ad-policies/) |

### 架空の温泉宿での使い方

| 相談の場面 | ヒントの案 | 広告から案内するページ |
| --- | --- | --- |
| 初めての日本旅行で、家族で入れる貸切風呂のある宿を比較 | 家族で同じ時間に入浴したい旅行者向けの、貸切風呂を予約できる温泉宿 | 英語の貸切風呂案内。利用条件・料金・空き状況と予約ボタンを掲載 |
| レンタカーなしで温泉地に行けるか調べている | 最寄り駅からの送迎を利用でき、公共交通での訪問を計画できる温泉宿 | 英語のアクセス案内。運行時刻、集合場所、予約方法を掲載 |

宿泊施設へのヒアリングで事実を確認したうえで、広告実費、表示回数、クリック、予約導線への遷移、完了した予約を追う。CPCは実費÷クリック数、CPMは実費÷表示回数×1,000、CPAは実費÷定義済みの成果数。分母がゼロ、未取得、または集計未確定のときは算出値を出さず、状態を示す。

## 日次確認に使う入口

- [OpenAIの広告ページ](https://openai.com/ads/) と [OpenAIの公式発表](https://openai.com/news/) で新しい機能・地域の告知を探す。
- [Ads Manager概要](https://help.openai.com/en/articles/20001206-ads-manager-overview) から、利用国・形式・予算・入札・請求・計測の詳細を原文で確認する。
- [広告ポリシー](https://openai.com/policies/ad-policies/) の変更履歴と [広告開発者向けドキュメント](https://developers.openai.com/ads/) を確認する。

比較時はタイトルや相対的な更新表記の変化だけで判断せず、関連する仕様の本文を比較する。変更点は確認日、公開日または発効日、地域・通貨・アカウント条件、変更前後、Hikariの提案や運用への影響、公式URLを記録する。アクセスできなかった項目は確認できた範囲と区別する。
