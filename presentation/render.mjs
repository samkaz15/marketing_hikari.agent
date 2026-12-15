/** Local-only renderer. Accept only a minimal customer brief, never the internal workbook. */
import fs from "node:fs/promises";
import path from "node:path";
import { Presentation, PresentationFile } from "@oai/artifact-tool";

const navy="#051C2C", blue="#2251FF", pale="#E8EFF6", muted="#456079";
const font="Hiragino Sans";
const num=x=>Number(x).toLocaleString("ja-JP");
const pct=x=>(Number(x)*100).toFixed(2)+"%";
function check(condition, code) { if(!condition) throw new Error(code); }

export function validate(brief) {
  check(Object.keys(brief).sort().join()==="company,goal,industry,price,views","unexpected_fields");
  for(const k of ["company","industry","goal"])
    check(typeof brief[k]==="string" && /^[\p{L}\dー・ ]{1,14}$/u.test(brief[k]),"label");
  check(Number.isSafeInteger(brief.price) && brief.price>0,"price");
  check(Object.keys(brief.views).sort().join()==="DR,MBR,WR","view_fields");
  for(const [period,r] of Object.entries(brief.views)){
    check(Object.keys(r).sort().join()==="cash_flow,conversions,cvr,end,estimated_increment,goal,month,period,revision,sessions,start","hidden_data");
    check(r.period===period && r.revision===brief.views.MBR.revision && Number.isInteger(r.revision)
      && [r.month,r.start,r.end].every(x=>/^\d{4}-\d{2}-\d{2}$/.test(x)) && r.month===brief.views.MBR.month
      && r.start>=r.month && r.end>=r.start && r.end.slice(0,7)===r.month.slice(0,7),"period");
    for(const k of ["sessions","conversions","goal","cvr"])
      check(/^\d+(\.\d+)?$/.test(String(r[k])) && Number.isFinite(+r[k]),"numeric");
    check(+r.sessions>0 && +r.conversions>=0 && +r.goal<=1 &&
      Math.abs(+r.conversions/+r.sessions-r.cvr)<1e-12,"numeric_mismatch");
    for(const k of ["cash_flow","estimated_increment"])
      check(r[k]===null || /^-?\d{1,15}(\.\d+)?$/.test(String(r[k])),"financial");
  }
}

function text(slide,name,value,x,y,w,h,size,options={}){
  check(x>=0 && y>=0 && x+w<=1280 && y+h<=720,"outside_canvas");
  const rows=value.split("\n").reduce((n,s)=>n+Math.max(1,Math.ceil(
    [...s].reduce((sum,c)=>sum+(c.charCodeAt(0)<128?0.57:1),0)*size/(w-8))),0);
  check(rows*size*1.12<=h+2,"text_overflow "+name);
  const box=slide.shapes.add({name,geometry:"textbox",position:{left:x,top:y,width:w,height:h},
    fill:"none",line:{fill:"none",width:0,style:"solid"}});
  box.text=value;
  box.text.style={typeface:font,fontSize:size,bold:!!options.bold,color:options.color??navy,
    alignment:options.align??"left",verticalAlignment:"middle",autoFit:"none",
    insets:{left:0,right:0,top:0,bottom:0}};
}
function table(s,rows){
  const tbl=s.tables.add({rows:rows.length,columns:3,left:66,top:193,width:1148,
    height:rows.length*74,columnWidths:[238,454,456],values:rows});
  rows.forEach((values,i)=>values.forEach((v,j)=>{
    check([...v].length<=(j?21:10),"cell_overflow "+v);
    const c=tbl.getCell(i,j);
    c.fill=i===0?navy:(i%2?"#FFFFFF":pale);
    c.text.style={typeface:font,fontSize:20,bold:i===0||j===0,color:i===0?"#FFFFFF":navy,
      verticalAlignment:"middle",alignment:"left"};
  }));
}
function bars(s,values,label,notes){
  s.charts.add("bar",{position:{left:68,top:214,width:660,height:310},
    categories:["実績","目標"],series:[{name:label,values,fill:blue}],hasLegend:false,
    dataLabels:{showValue:true,position:"outEnd",textStyle:{fontSize:18,typeface:font}},
    yAxis:{min:0,majorGridlines:{style:"solid",fill:pale,width:1}},
    xAxis:{textStyle:{fontSize:18,typeface:font}}});
  text(s,"measure",label,68,159,640,40,20,{bold:true});
  text(s,"reading",notes[0],786,194,420,110,32,{bold:true,color:blue});
  text(s,"interpretation",notes[1],786,323,420,202,23);
}
function build(brief,kind){
  validate(brief);
  const p=Presentation.create({slideSize:{width:1280,height:720}});
  const {company,industry,goal,price,views}=brief;
  const r=kind==="WR"?views.WR:views.MBR;
  const target=Math.ceil(+r.sessions*Number(r.goal)-1e-9), gap=target-Number(r.conversions);
  const prod=industry==="製造業", proof=prod?"加工事例":"授業の様子";
  const obstacle=prod?"対応できる材質":"参加できる曜日";
  const intent=prod?"図面がなくても相談できるか":"初めてでも授業についていけるか";
  const test=prod?"材質と納期の目安":"曜日と対象学年";
  const name={proposal:"改善提案",WR:"週次報告",MBR:"月次報告"}[kind];
  const stamp=r.start+"  –  "+r.end;
  let index=0;
  const pages=[];
  function page(section,title,conclusion,source="日次集計 08・月次集計 07"){
    const s=p.slides.add();
    s.background.fill="#FFFFFF";
    ++index;
    text(s,"section",name+"　 /　"+section,66,28,650,33,19,{bold:true,color:blue});
    text(s,"account",company+"　｜　架空事例",740,28,474,33,18,{align:"right",color:muted});
    text(s,"conclusion",title,66,71,1148,80,39,{bold:true});
    text(s,"decision",conclusion,66,551,1148,74,23,{bold:true,color:blue});
    text(s,"evidence",source+"　　"+stamp+"　　第"+r.revision+"版",66,646,1060,43,16,{color:muted});
    text(s,"page",String(index).padStart(2,"0"),1136,646,78,43,18,{align:"right",bold:true});
    pages.push({page:index,section,source});
    return s;
  }
  function grid(section,title,conclusion,rows,source){
    const s=page(section,title,conclusion,source);
    if (["市場","顧客理解","全体方針","SNS","工程","次の対応"].includes(section)) {
      rows.slice(1).forEach(([label,detail,next],i)=>{
        const x=66+i*394;
        text(s,"index-"+i,"0"+(i+1),x,184,340,56,34,{bold:true,color:blue});
        text(s,"label-"+i,label,x,254,354,64,30,{bold:true});
        text(s,"detail-"+i,detail,x,328,350,95,24);
        text(s,"next-"+i,rows[0][2]+"\n"+next,x,427,352,104,19,{color:muted});
      });
    } else {
      table(s,rows);
      pages.at(-1).table=true;
    }
  }
  function comparison(){
    const s=page("目標との比較",goal+"は"+r.conversions+"件、目標は"+target+"件",
      gap>0?"同じ流入数で目標に達するには、完了率を"+pct(r.cvr)+"から"+pct(r.goal)+"へ引き上げる必要があります。":
      "完了率は"+pct(r.cvr)+"です。目標の"+pct(r.goal)+"を達成しました。");
    bars(s,[+r.conversions,target],goal+"の件数",[
      (gap>0?"あと"+gap+"件":"目標に到達"),num(r.sessions)+"セッションを集計しました。目標件数は目標率を掛けた値の端数を切り上げています。"]);
    pages.at(-1).chart=true;
  }
  if(kind==="proposal"){
    const cover=p.slides.add(); ++index;
    cover.background.fill="#FFFFFF";
    text(cover,"label",company+"　御中",68,68,1110,65,27,{color:blue,bold:true});
    text(cover,"cover",goal+"を増やすための改善提案",68,222,1148,125,54,{bold:true});
    text(cover,"subtitle",test+"を先に伝え、申込前の迷いを減らす",68,364,1140,92,31);
    text(cover,"context",stamp+"　／　第"+r.revision+"版　／　架空事例・検討用",68,620,1140,48,18,{color:muted});
    pages.push({page:1,section:"表紙",source:"架空案件"});
    comparison();
    grid("現状","訪問から入金までの確認範囲","次の調査では、受付後の成約件数を案件ごとに照合します。",[
      ["段階","確認できたこと","追加で確認すること"],["訪問",num(r.sessions)+"セッション","新規と再訪の内訳"],
      [goal,num(r.conversions)+"件","有効な案件の割合"],["入金","実績CFは"+num(r.cash_flow)+"円","入金までの日数と返金"]],"集計 07・顧客財務 04");
    grid("市場","需要の大きさを見積もるための調査項目","対象地域と期間をそろえ、調査前の推測を市場規模に含めません。",[
      ["範囲","必要な情報","確認先"],["市場全体",prod?"発注企業数と年間発注額":"対象学年の人口と年間受講費","公開統計・業界団体"],
      ["対応可能な層",prod?"加工範囲と配送地域":"通学圏と開講時間","提供条件"],["受け入れ上限",prod?"設備別の空き時間":"講師と教室の空き枠","稼働台帳"]],"調査票 14・確認前の項目");
    grid("競合","申込前に比較される条件","競合の公開ページを同じ日に確認し、記載がなければ「不明」と記録します。",[
      ["比較項目","自社で確認する点","競合の観察項目"],["対応範囲",obstacle,"申込前の説明位置"],["費用","追加費用が生じる条件","価格の単位と対象範囲"],
      ["申込方法","必要な入力項目","完了までの手順数"]],"調査票 14・調査計画");
    grid("顧客理解","申込を迷う理由の仮説","「"+intent+"」を問い合わせ記録と面談で確かめます。",[
      ["場面","迷いの仮説","確かめる方法"],["初回訪問",obstacle+"が分からない","検索語を調べる"],
      ["比較",proof+"が見つからない","閲覧した順序を調べる"],["申込","必要な情報が手元にない","入力欄ごとの離脱を調べる"]],"調査票 14・未検証の仮説");
    grid("経営課題","流入後の離脱箇所はまだ特定できません","フォームの表示、入力開始、完了を別々に計測する案です。",[
      ["計測点","現状","判定に使う指標"],["ページ訪問",num(r.sessions)+"セッション","入力開始率"],["入力開始","未計測","途中離脱率"],["完了",num(r.conversions)+"件","有効な"+goal+"の割合"]]);
    grid("目標","必要な完了件数を訪問数から逆算","最終判断では、申込後の成約、入金、追加支出も確認します。",[
      ["指標","実績","目標または条件"],["流入",num(r.sessions)+"セッション","現在の流入数を維持"],
      ["完了率",pct(r.cvr),pct(r.goal)],["完了件数",r.conversions+"件",target+"件"]]);
    grid("全体方針","申込条件の説明を優先し、広告増額は保留","まず既存の流入で検証し、成約と粗利が確認できてから予算を判断します。",[
      ["選択肢","期待する変化","判断"],["説明を追加",obstacle+"を確認できる","先に試す"],["入力欄を削減","途中離脱が減る","受付に必要な情報を確認"],
      ["広告を増額","訪問が増える","成約と粗利の照合まで保留"]],"改善施策 22・提案");
    grid("SNS",proof+"を短い動画で紹介する案","掲載許諾を確認し、投稿ごとに申込ページへの遷移を計測します。",[
      ["構成","伝える内容","確認指標"],["冒頭",obstacle,"冒頭の視聴維持率"],["中盤",proof,"最後まで見た割合"],["最後",goal+"の手順","申込ページへの遷移数"]],"SNS企画 09・提案");
    grid("ウェブサイト","検索結果と申込ページの説明をそろえる","文章と写真の利用条件を確認した後、スマートフォンでも表示を点検します。",[
      ["箇所","変更案","必要な素材"],["検索見出し",goal+"の条件を明示","対象条件の一覧"],["ページ冒頭",test+"を表示","承認済みの写真と原稿"],["申込欄","用意する情報を先に案内","受付担当の確認記録"]],"サイト改善案 10・制作素材 19");
    grid("広告と顧客対応","広告別に申込後の成果まで追う","配信停止や同意の撤回を受けた場合は、対象者への連絡を停止します。",[
      ["担当","照合する情報","判断"],["広告","広告と表示したページの版","条件が一致するか"],["ページ制作","表示した版と完了件数","入力の障壁が減ったか"],
      ["顧客対応","受付と成約の記録","成約後に粗利が残るか"]],"広告 11・LP 12・CRM 13");
    grid("収益の試算","成約数で変わる追加売上の試算","仮の単価は"+num(price)+"円です。費用と入金時期が決まるまで回収時期は未確定です。",[
      ["シナリオ","追加成約の仮定","追加売上"],["弱気","0件","0円"],["基本","1件",num(price)+"円"],["強気","2件",num(price*2)+"円"]],"提案用の仮定・売上試算");
    grid("工程","素材の確認から計測テストまでの予定","権利未確認の素材がある場合は、該当箇所の公開を保留します。",[
      ["時期","担当と作業","完了条件"],["第1週","窓口担当が条件と素材を用意","掲載許諾を確認"],["第2週","制作担当が比較用ページを作成","表示と申込を検収"],
      ["第3週以降","分析担当が反応を集計","必要な標本数と期間に到達"]],"工程表 16・期間は仮定");
    grid("支援範囲","比較テストを始めるための判断事項","対象ページ、検証費用の上限、承認担当が決まり次第、見積もりを確定します。",[
      ["区分","提案範囲","確認事項"],["制作","申込ページの改訂と計測","対象ページと修正回数"],["費用","作業時間に基づく見積もり","広告費と撮影費は別途"],
      ["検収","表示と完了件数の照合","担当者と回答期限"]],"契約条件案 18・検討用");
  } else {
    comparison();
    if(kind==="MBR"){
      grid("収支","実績キャッシュフローと基準との差","比較基準は推計です。施策だけで生じた差額とは断定できません。",[
        ["項目","金額","計算方法"],["実績",num(r.cash_flow)+"円","対象期間の入金から支出を控除"],
        ["基準の推計",num(r.cash_flow-r.estimated_increment)+"円","施策がない場合を仮定"],
        ["差額の推計",num(r.estimated_increment)+"円","実績から基準を控除"]],"顧客財務 04・架空の入出金");
    }
    grid("判断の前提","結果を読み取る際の注意点","入力途中の離脱と受付後の成約を分けて調べます。",[
      ["項目","集計の範囲","留意点"],["集計対象",num(r.sessions)+"セッション","対象期間の自然流入"],
      ["完了率",pct(r.cvr),"日ごとの分子と分母を合算"],["通常時の評価","除外承認は0件","全件を集計対象とした"]]);
    grid("次の対応",test+"を先に示す案","成約率が下がるか、計測に不備があれば拡大を止めます。",[
      ["担当","次の対応","判断時期"],["受付担当",obstacle+"を確認","次の営業日"],["制作担当",proof+"の掲載許可を確認","制作開始前"],
      ["分析担当",goal+"から成約までを照合","次回の報告時"]],"改善施策 22・提案");
  }
  return {p,pages};
}

export async function render(brief,out,kind){
  const {p,pages}=build(brief,kind);
  await fs.mkdir(out,{recursive:true});
  const file=path.join(out,kind+".pptx");
  await (await PresentationFile.exportPptx(p)).save(file);
  for(const [i,slide] of p.slides.items.entries()){
    const image=await p.export({slide,format:"png",scale:1});
    await fs.writeFile(path.join(out,kind+"-"+(i+1)+".png"),new Uint8Array(await image.arrayBuffer()));
  }
  await fs.writeFile(path.join(out,kind+".json"),JSON.stringify(pages));
}

if (process.argv[1] && path.basename(process.argv[1])==="render.mjs") {
  const brief=JSON.parse(await fs.readFile(process.argv[2],"utf8"));
  for(const kind of ["proposal","WR","MBR"]) await render(brief,process.argv[3],kind);
}
