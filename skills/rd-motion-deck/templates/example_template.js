// 範例：把內容放到公司範本真正的母片上（SKILL.md §5「套用簡報模板」）。
//   node build_deck.js                                   → 產生 content.pptx（只有內容）
//   python <rmd>/scripts/apply_template.py inspect 公司範本.pptx --map template_map.json
//   python <rmd>/scripts/apply_template.py apply content.pptx --template 公司範本.pptx --map template_map.json --out 主題名稱.pptx
// 內容區：x 0.6～12.7、y 2.0～6.95（標題以下）。頁首、頁尾、頁碼、Logo 都由範本提供，不要自己畫。
const path = require("path");
const pptxgen = require("pptxgenjs");
const { makeDeck } = require("./deck_helpers");

const pptx = new pptxgen();
pptx.layout = "LAYOUT_WIDE"; // 一律用這個尺寸寫，套用時會縮放到範本的尺寸
pptx.title = "TMR 磁阻感測器";

const D = makeDeck(pptx, {
  template: true,
  colors: { ink: "333333", sub: "595959", accentOnLight: "C55A11", panel: "F2F2F2", line: "D9D9D9" }, // 換成範本的顏色
  mediaDir: path.join(__dirname, "media"),
});
const { C, M } = D;

D.cover({ title: "TMR 磁阻感測器：從原理到對位設計", subtitle: "技術分享", presenter: "講者［請填入］｜日期［請填入］" })
  .addNotes("開場 30 秒。");
{
  const s = D.lightSlide();
  D.title(s, "聽完之後，你可以…");
  D.card(s, 0.6, 2.2, 3.9, 3.6, "① 說出差別", "TMR 和霍爾元件\n量的東西不一樣", C.ink);
  D.card(s, 4.7, 2.2, 3.9, 3.6, "② 看懂規格", "datasheet 上哪幾個數字\n真的會影響設計", C.ink);
  D.card(s, 8.8, 2.2, 3.9, 3.6, "③ 檢查對位", "用一張檢查清單\n判斷磁鐵擺得夠不夠準", C.accentOnLight);
  s.addNotes("先講收穫。");
}
{
  const s = D.lightSlide();
  D.title(s, "平行低阻、反平行高阻");
  D.video(s, "p04", 0.66, 2.1, 7.6); // 高 4.275，加上播放提示不超過 y 6.95
  ["① 固定層的磁化方向不動", "② 自由層跟著外加磁場轉", "③ 夾角決定電阻"].forEach((t, i) =>
    s.addText(t, { x: 8.8, y: 2.1 + i * 1.3, w: 3.9, h: 1.15, fontFace: M, fontSize: 18, color: C.ink, valign: "top" }));
  s.addNotes("播放動畫（約 20 秒，靜音）。");
}
{
  const s = D.lightSlide();
  D.title(s, "偏心越大，角度誤差越大");
  s.addChart(pptx.ChartType.line, [{ name: "角度誤差", labels: ["0", "", "", "", "", "偏心 →"], values: [0.2, 0.6, 1.4, 2.6, 4.2, 6.2] }], {
    x: 0.6, y: 2.0, w: 7.6, h: 4.3, chartColors: [C.accentOnLight], lineSize: 3, lineDataSymbol: "none",
    valAxisHidden: true, valGridLine: { style: "none" }, catAxisLabelFontSize: 14, showLegend: false });
  D.illustrative(s, 8.2, 2.0);
  D.bullets(s, ["誤差上升得比直線快", "實際曲線取決於磁鐵尺寸與氣隙", "要定量，請實測或用模擬工具"], 8.7, 2.3, 4.0, 3.8, { size: 18 });
  D.source(s, "此圖為示意，非實測數據。", { y: 6.5 });
  s.addNotes("此圖為示意。");
}
{
  const s = D.lightSlide();
  D.title(s, "四種磁感測技術比一比");
  D.table(s, [["技術", "主要感測", "靈敏度", "功耗"], ["霍爾 Hall", "磁場分量大小", "低", "較高"], ["AMR", "磁場方向", "中", "中"],
    ["GMR", "磁場方向", "中高", "中"], ["TMR", "磁場方向", "高", "低"]], 0.6, 2.2, 12.1, [3.1, 3.6, 2.7, 2.7], { emphasizeRow: 4 });
  s.addText([{ text: "參考資料：" }, { text: "範例連結", options: { hyperlink: { url: "https://example.com/" } } }],
    { x: 0.6, y: 6.2, w: 12.1, h: 0.4, fontFace: M, fontSize: 14, color: C.sub, margin: 0 });
  s.addNotes("典型量級，依規格書為準。");
}
D.section("量的是磁場「方向」，不是大小").addNotes("帶走一句話，接著 Q&A。");
D.closing();

pptx.writeFile({ fileName: path.join(__dirname, "content.pptx") }).then((f) => console.log("wrote", f));
