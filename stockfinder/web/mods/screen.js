// Signals (screener, table, map, row details), Degen plays and Buzz depth.
// Server side: engine/screener.py, explain.py, setups.py, buzzlab.py.
'use strict';
(function(){
  const S = window.SFScreen = {};
  const el = id => document.getElementById(id);
  const n1 = v => v==null||isNaN(v) ? '—' : (+Number(v).toFixed(1)).toString();
  const s1 = v => v==null||isNaN(v) ? '—' : (v>0?'+':'')+(+Number(v).toFixed(1));
  const signed = v => v==null ? '—' : (v>0?'+':'')+(+Number(v).toFixed(2))+'%';
  const plural = (n, w) => `${n} ${w}${n===1?'':'s'}`;
  const tkArg = t => esc(JSON.stringify(t));          // safe inside a double-quoted onclick
  const demoTag = what => `<span class="chip amb" title="Made up in memory for the demo, never saved">${esc(what||'demo data')}</span>`;
  // the dialog element is shared by every module, so handlers go on our own wrapper inside it
  const modal = html => { openModal(`<div id="scMod">${html}</div>`); return el('scMod'); };
  const COMP_COL = {mention_volume:'#1FA3CC', mention_velocity:'#9B6BFF', social_sentiment:'#D98A1F', news_sentiment:'#E255B4', price_momentum:'#17A673', smart_money:'#A39BC9'};
  const COMP_TERM = {mention_volume:'mention_volume', mention_velocity:'mention_velocity', social_sentiment:'sentiment', news_sentiment:'sentiment', price_momentum:'momentum', smart_money:'smart_money'};
  const RATE_COL = {'Strong Buy':'var(--r-legendary)', Buy:'var(--r-epic)', Watch:'var(--r-rare)', Neutral:'var(--r-common)', Avoid:'var(--r-poor)'};
  const RATE_ORD = {Avoid:0, Neutral:1, Watch:2, Buy:3, 'Strong Buy':4};

  SF.css(`
.research-summary{font-size:12.5px;background:var(--s2);border:1px solid var(--line);border-radius:10px;margin-top:10px;padding:9px 12px}
.research-summary summary{cursor:pointer;line-height:1.7;font-weight:600}
.research-summary summary span{display:inline-block;color:var(--mut);margin-left:10px;font-weight:400}
.research-summary b{color:var(--txt)}
.research-summary dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 14px;line-height:1.45}
.research-summary dt{color:var(--mut)} .research-summary dd{margin:0;overflow-wrap:anywhere}
.research-summary p{margin:0}
#scMore>summary{cursor:pointer;font-size:12.5px;padding:8px 18px;color:var(--mut);border-bottom:1px solid var(--line)}
#scMore>summary:hover{color:var(--txt)}
#scMore .scq-pre{padding:10px 18px}
#scMsg:empty{display:none}
#scShell .toolbar{padding-block:8px}
.scq{padding:12px 18px 10px;border-bottom:1px solid var(--line);display:grid;gap:8px}
.scq-row{display:flex;gap:8px;align-items:center}
.scq-in{position:relative;flex:1;min-width:0}
.scq-in input{width:100%;font-family:var(--f-mono);font-size:13.5px;padding:9px 34px 9px 12px;background:var(--bg2)}
.scq-in input.bad{border-color:var(--loss-b)}
.scq-in .clr{position:absolute;right:5px;top:50%;transform:translateY(-50%);padding:3px 6px;border:0;background:none;color:var(--mut)}
.scq-err{font-size:12.5px;color:var(--loss-txt)} .scq-err pre{margin:0 0 3px;font-size:12.5px;line-height:1.35;color:var(--txt);white-space:pre-wrap;word-break:break-word}
.scq-err pre u{text-decoration:underline wavy var(--loss);text-underline-offset:4px;background:var(--loss-t)}
.scq-pre{display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:12px;color:var(--mut)}
.scp{font-size:12px;padding:3px 9px;border-radius:20px;background:transparent;border-color:var(--line);color:var(--txt);gap:6px}
.scp b{color:var(--mut);font-weight:600} .scp.on{background:var(--cyan-t);border-color:var(--cyan-b)} .scp.mine{border-color:var(--violet-b)}
.scp.zero{color:var(--mut)}
.scq-sum{display:flex;gap:6px 12px;flex-wrap:wrap;align-items:center;font-size:12.5px;color:var(--mut)} .scq-sum b{color:var(--txt)}
.scf{display:inline-flex;align-items:center;gap:7px;padding:2px 9px;border-radius:7px;background:var(--s2);border:1px solid var(--line);font-size:12px}
.scf code{font-size:11.5px;color:var(--txt)} .scf i{display:inline-block;width:44px;height:4px;border-radius:3px;background:var(--s3);overflow:hidden} .scf i>u{display:block;height:100%;background:var(--cyan)}
.sc-ac{position:fixed;z-index:70;max-height:330px;overflow:auto;background:var(--s2);border:1px solid var(--line2);border-radius:10px;box-shadow:0 16px 44px rgba(0,0,0,.55);padding:4px;min-width:340px;max-width:640px}
.sc-ac div{display:grid;grid-template-columns:minmax(110px,auto) 1fr auto;gap:12px;padding:5px 10px;border-radius:7px;cursor:pointer;font-size:12.5px;align-items:baseline}
.sc-ac div.on{background:var(--s3)} .sc-ac code{color:var(--info-txt)} .sc-ac span{color:var(--mut);min-width:0} .sc-ac em{font-style:normal;color:var(--dim);font-size:11.5px;font-variant-numeric:tabular-nums}
#scShell button[hidden]{display:none}
.sc-tools{display:inline-flex;gap:8px;align-items:center;margin-left:auto} #scShell .toolbar{gap:8px 10px}
#scCount{font-size:13px;white-space:nowrap}
.sc-sel{display:flex;gap:8px;align-items:center;padding:8px 18px;background:var(--cyan-t);border-bottom:1px solid var(--cyan-b);font-size:13px;flex-wrap:wrap}
#scBody .scroll{max-height:max(460px,calc(100vh - 300px))}
.sct td,.sct th{padding-left:9px;padding-right:9px} .sct.dense td{padding-top:3px;padding-bottom:3px;font-size:12.5px} .sct.dense .nm{display:none}
.sct .c0{position:sticky;left:0;z-index:1;background:var(--s1);padding:0 0 0 14px;width:62px} .sct .c1{position:sticky;left:62px;z-index:1;background:var(--s1)}
.sct th.c0,.sct th.c1{z-index:4} .sct tbody tr:hover .c0,.sct tbody tr:hover .c1{background:var(--s2)} .sct tbody tr.sel td,.sct tbody tr.sel .c0,.sct tbody tr.sel .c1{background:color-mix(in srgb,var(--cyan) 9%,var(--s1))}
.sct .c0 input{vertical-align:middle} .sct .c0 button{border:0;background:none;padding:4px 5px;color:var(--mut)} .sct .c0 button:hover{color:var(--txt)} .sct .c0 button.on svg{transform:rotate(90deg)}
.sct tr.sc-x>td{padding:0;background:var(--bg2);white-space:normal} .sct tr.sc-x .in{position:sticky;left:0;padding:14px 18px 18px}
.scx-top{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.scx-2{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:16px 28px} .scx-2>div{min-width:0} .narrow .scx-2{grid-template-columns:minmax(0,1fr)}
@media(max-width:1250px){.scx-2{grid-template-columns:minmax(0,1fr)}}
.scx h5{margin:0 0 8px;font-size:13px;font-weight:650} .scx p{margin:8px 0;font-size:12.5px;line-height:1.55;color:var(--mut)} .scx p b{color:var(--txt)}
.scs{position:relative;height:18px;border-radius:5px;background:var(--s3);display:flex;overflow:hidden} .scs>i{display:block;height:100%;border-right:2px solid var(--bg2)}
.scs-t{position:relative;height:38px;font-size:10.5px;color:var(--mut)} .scs-t span{position:absolute;top:0;transform:translateX(-50%);white-space:nowrap;padding-top:6px;text-align:center;line-height:1.15} .scs-t span::before{content:"";position:absolute;left:50%;top:0;width:1px;height:5px;background:var(--dim)}
.sce{display:grid;gap:4px;font-size:12.5px} .sce>div{display:grid;grid-template-columns:minmax(118px,150px) minmax(60px,1fr) 44px 92px 62px;gap:10px;align-items:center;min-height:22px}
.sce .hd{color:var(--mut);font-size:11.5px;min-height:16px} .sce .r{text-align:right;font-variant-numeric:tabular-nums} .sce .bar{height:8px;border-radius:4px;background:var(--s3);overflow:hidden;position:relative} .sce .bar i{display:block;height:100%;border-radius:4px} .sce .bar u{position:absolute;left:50%;top:0;bottom:0;width:1px;background:var(--mut);opacity:.6}
.scw{display:grid;gap:3px;font-size:12.5px} .scw>div{display:grid;grid-template-columns:minmax(118px,150px) 1fr 52px;gap:10px;align-items:center;min-height:21px} .scw .t{position:relative;height:12px;background:var(--s2);border-radius:3px} .scw .t i{position:absolute;top:0;bottom:0;border-radius:3px;min-width:2px} .scw .r{text-align:right;font-variant-numeric:tabular-nums} .scw .tot{font-weight:650}
.scr{display:grid;gap:5px;font-size:12.5px;margin-top:6px} .scr>div{display:flex;gap:8px;align-items:baseline;color:var(--mut)} .scr b{color:var(--txt);font-weight:600} .scr .no{opacity:.65}
.scwi>div{display:grid;grid-template-columns:minmax(118px,150px) minmax(90px,1fr) 34px 74px 118px;gap:10px;align-items:center;font-size:12.5px;min-height:28px} .scwi input{width:100%} .scwi .r{text-align:right;font-variant-numeric:tabular-nums}
.scwi-s{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap;margin-bottom:8px} .scwi-s .big{font-family:var(--f-display);font-size:32px;font-weight:750;font-stretch:80%;line-height:1}
.scx table td,.scx table th{padding:5px 10px;font-size:12.5px} .scx table th{position:static;background:none} .scx table td:first-child,.scx table th:first-child{padding-left:0}
.scx .callout{padding:9px 12px;font-size:12.5px;margin-top:10px}
.scm{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0} .scm>div{padding:12px 18px 16px;min-width:0} .scm>div+div{border-left:1px solid var(--line)} @media(max-width:1300px){.scm{grid-template-columns:minmax(0,1fr)}.scm>div+div{border-left:0;border-top:1px solid var(--line)}}
.scm .ctl{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px;font-size:12px;color:var(--mut)} .scm select{padding:4px 8px;font-size:12.5px;max-width:158px}
.sccol{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px 18px;padding:12px 18px} .sccol h5{grid-column:1/-1;margin:8px 0 2px;font-size:12px;color:var(--mut);font-weight:600} .sccol label{font-size:13px;gap:7px;min-width:0}
.scord{display:flex;gap:5px;flex-wrap:wrap;padding:0 18px 10px} .scord span{display:inline-flex;align-items:center;gap:2px;background:var(--s2);border:1px solid var(--line);border-radius:7px;font-size:12px;padding:1px 3px 1px 8px} .scord button{border:0;background:none;padding:2px 3px;color:var(--mut)} .scord button:hover{color:var(--txt)}
.bzg{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:0} .bzg>div{padding:14px 18px;min-width:0} .bzg>div+div{border-left:1px solid var(--line)} @media(max-width:1200px){.bzg{grid-template-columns:minmax(0,1fr)}.bzg>div+div{border-left:0;border-top:1px solid var(--line)}}
.bzk{margin-bottom:12px;font-size:12.5px} .bzk h5{margin:0 0 3px;font-size:13px;font-weight:650} .bzk p{margin:0 0 5px;color:var(--mut);line-height:1.45}
.bzk .chip{cursor:pointer;color:var(--txt);margin:0 5px 5px 0;font-size:12px}
.mixb{display:flex;height:10px;border-radius:4px;overflow:hidden;background:var(--s3);min-width:120px} .mixb i{display:block;height:100%;border-right:1px solid var(--s1)}
.dgx{margin-top:10px;font-size:12px;border-top:1px solid var(--line);padding-top:9px} .dgx .hd{display:flex;justify-content:space-between;gap:8px;color:var(--mut);margin-bottom:5px}
.dgp{display:grid;gap:3px;margin-top:7px} .dgp>div{display:grid;grid-template-columns:30px 1fr;gap:8px;color:var(--mut);line-height:1.4} .dgp b{color:var(--txt);text-align:right;font-variant-numeric:tabular-nums}
.dgl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-top:9px} .dgl>div{background:var(--s1);border:1px solid var(--line);border-radius:8px;padding:6px 9px;min-width:0} .dgl .l{color:var(--mut);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis} .dgl .v{font-weight:650;font-size:14px;font-variant-numeric:tabular-nums} .dgl .x{color:var(--mut);font-size:11px;line-height:1.35}
.dghead{display:flex;gap:10px 18px;align-items:center;flex-wrap:wrap;padding:11px 18px;font-size:12.5px;color:var(--mut)} .dghead input{width:110px;padding:5px 9px} .dghead select{padding:5px 8px}
.dgstats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;padding:0 18px 12px}
.hm .vz-heat th:first-child{width:52px}
.cy{color:var(--cyan)}.vio{color:var(--violet-txt)}
#dmExplain{margin-top:18px} #dmExplain .scx{background:var(--bg2);border:1px solid var(--line);border-radius:12px;padding:12px 14px 14px}
@media(max-width:620px){
  .scq-row,.sc-tools,.scx-top .segs{flex-wrap:wrap}
  .scq-in{flex-basis:100%}
  .sc-tools{margin-left:0}
  .sc-ac{min-width:0;max-width:calc(100vw - 24px)}
  .scx .sce,.scx .scwi{overflow-x:auto}
  .sct .c0{left:auto}
  .sct .c1{left:0;max-width:132px;overflow:hidden;text-overflow:ellipsis}
  .sccol{grid-template-columns:repeat(2,minmax(0,1fr))}
}
`);

  // =========================================================== columns =====
  // get → sortable raw value (also used by CSV and the map), html → cell
  const tech = k => r => r.tech ? r.tech[k] ?? null : null;
  const opt = k => r => r.options ? r.options[k] ?? null : null;
  const num = (v, html, c) => ({v, html, c});
  const dte = r => { if(!r.earnings_date) return null; const d=Math.round((new Date(new Date(r.earnings_date*1000).toDateString())-new Date(new Date().toDateString()))/864e5); return d>=0?d:null; };
  const pctCell = v => v==null?'<span class="mutc">—</span>':`<span class="${cls(v)}">${pct1(v)}</span>`;
  const plain = (v, suf='') => v==null?'<span class="mutc">—</span>':n1(v)+suf;
  const sgnCell = v => v==null?'<span class="mutc">—</span>':`<span class="${cls(v)}">${sgn(v)}</span>`;
  const velocity = r=>r.velocity_available===false||!r.prior_mentions?null:(r.velocity_mentions??r.mentions)/r.prior_mentions;
  const social = r=>r.social_count===0?null:r.social_sentiment;
  const news = r=>r.news_count===0?null:r.news_sentiment;
  const C = (id, label, group, get, html, o={}) => ({id, label, group, get, html:html||(r=>plain(get(r))), ...o});
  const COLS = [
    C('ticker','Ticker','Basics', r=>r.ticker, null, {text:1, fixed:1}),
    C('rating','Rating','Basics', r=>RATE_ORD[r.rating] ?? null, r=>`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating||'—')}</span>`, {term:'rating', csv:r=>r.rating}),
    C('score','Signal','Basics', r=>r.score, r=>r.score==null?'—':`<span class="scorebar" style="width:64px"><i style="width:${+r.score}%"></i></span> <b class="num">${+r.score}</b>`, {term:'signal_score', ref:60, map:1, long:'Signal score'}),
    C('price','Price','Basics', r=>r.price, r=>money(r.price), {}),
    C('day_change_pct','Day','Basics', r=>r.day_change_pct, r=>pctCell(r.day_change_pct), {map:1, ref:0, long:'Day change %'}),
    C('chg_5d','1W','Basics', r=>r.chg_5d, r=>pctCell(r.chg_5d), {map:1, ref:0, long:'1-week change %'}),
    C('chg_1mo','1M','Basics', r=>r.chg_1mo, r=>pctCell(r.chg_1mo), {map:1, ref:0, long:'1-month change %'}),
    C('spark','30d','Basics', r=>(r.spark||[]).length>1 ? (r.spark.at(-1)/r.spark[0]-1)*100 : null, r=>miniSpark(r.spark), {long:'30-day chart'}),
    C('sector','Sector','Basics', r=>r.sector||null, r=>r.sector?esc(r.sector):'<span class="mutc">—</span>', {text:1}),
    C('mentions','Mentions','Crowd', r=>r.mentions, r=>`${r.mentions??'—'}${r.velocity_spike?' '+FLAME():''}${r.is_trending_stocktwits?' '+TREND():''}`, {term:'mention_volume', map:1}),
    C('velocity','Velocity','Crowd', velocity, r=>velocity(r)==null?'—':velocity(r).toFixed(1)+'x', {term:'mention_velocity', map:1, ref:1, long:'Mentions vs matched sources a day ago'}),
    C('sources','Sources','Crowd', r=>(r.sources||[]).length, r=>`<span class="srcs left">${srcPills(r.sources)}</span>`, {term:'apewisdom', csv:r=>(r.sources||[]).join(' ')}),
    C('social_sentiment','Social','Crowd', social, r=>sgnCell(social(r)), {term:'sentiment', map:1, ref:0, long:'Social sentiment'}),
    C('news_sentiment','News','Crowd', news, r=>sgnCell(news(r)), {term:'sentiment', map:1, ref:0, long:'News sentiment'}),
    C('opportunity','Opportunity','Research', r=>r.models?.opportunity, null, {map:1, long:'Experimental opportunity score out of 100'}),
    C('coverage','Coverage','Research', r=>r.models?.confidence, r=>plain(r.models?.confidence,'%'), {map:1, long:'Evidence coverage, not a probability of profit'}),
    C('attention','Attention','Research', r=>r.models?.attention, null, {map:1, long:'Attention score out of 100'}),
    C('catalyst','Catalyst','Research', r=>r.models?.catalyst, r=>esc(r.models?.catalyst||'—'), {text:1}),
    C('streak','Streak','Crowd', r=>S.streaks?.[r.ticker]?.buy_streak_days ?? null, r=>{ const n=S.streaks?.[r.ticker]?.buy_streak_days; return n==null?'<span class="mutc">—</span>':n+'d'; }, {term:'signal_streak', long:'Buy streak (days)'}),
    C('momentum','Momo','Price', r=>r.momentum, r=>sgnCell(r.momentum), {term:'momentum', map:1, ref:0, long:'Momentum'}),
    C('rel_volume','Rel vol','Price', r=>r.rel_volume, r=>r.rel_volume==null?'<span class="mutc">—</span>':`<span class="${r.rel_volume>=2?'amb':''}">${Number(r.rel_volume).toFixed(2)}x</span>`, {term:'rel_volume', map:1, ref:1, long:'Relative volume'}),
    C('rsi','RSI','Technical', tech('rsi'), r=>{ const v=tech('rsi')(r); return v==null?'<span class="mutc">—</span>':`<span class="${v>=70?'amb':v<=30?'cy':''}">${v.toFixed(0)}</span>`; }, {term:'rsi', map:1, ref:50, long:'RSI (14)'}),
    C('trend','Trend','Technical', tech('trend'), r=>{ const l=tech('trend_label')(r); return l?`<span class="${l==='Uptrend'?'pos':l==='Downtrend'?'neg':'mutc'}">${esc(l)}</span>`:'<span class="mutc">—</span>'; }, {term:'trend_votes', csv:tech('trend_label')}),
    C('vs_sma50','vs 50d','Technical', tech('vs_sma50'), r=>pctCell(tech('vs_sma50')(r)), {map:1, ref:0, long:'vs 50-day average %'}),
    C('vs_sma200','vs 200d','Technical', tech('vs_sma200'), r=>pctCell(tech('vs_sma200')(r)), {map:1, ref:0, long:'vs 200-day average %'}),
    C('from_high','Off high','Technical', tech('from_high'), r=>pctCell(tech('from_high')(r)), {map:1, long:'From 52-week high %'}),
    C('rs_1m','RS 1M','Technical', tech('rs_1m'), r=>{ const v=tech('rs_1m')(r); return v==null?'<span class="mutc">—</span>':`<span class="${cls(v)}">${s1(v)}</span>`; }, {term:'relative_strength', map:1, ref:0, long:'Ahead of SPY, 1 month (pts)'}),
    C('rs_3m','RS 3M','Technical', tech('rs_3m'), r=>{ const v=tech('rs_3m')(r); return v==null?'<span class="mutc">—</span>':`<span class="${cls(v)}">${s1(v)}</span>`; }, {term:'relative_strength', map:1, ref:0, long:'Ahead of SPY, 3 months (pts)'}),
    C('atr_pct','ATR %','Technical', tech('atr_pct'), r=>plain(tech('atr_pct')(r),'%'), {term:'atr', map:1, long:'ATR %'}),
    C('vol30','Volatility','Technical', tech('vol30'), r=>plain(tech('vol30')(r),'%'), {term:'volatility', map:1, long:'Volatility % (annual)'}),
    C('smart_money','Smart $','Company', r=>r.smart_money||null, r=>`<span title="${esc((r.smart_notes||[]).join(' · '))}">${r.smart_money?sgnCell(r.smart_money):'<span class="mutc">·</span>'}</span>`, {term:'smart_money', map:1, ref:0, long:'Smart money'}),
    C('quality_score','Investor','Company', r=>r.quality_score, r=>r.quality_score==null?'<span class="mutc">—</span>':`<span class="${r.quality_score>=65?'pos':r.quality_score<40?'neg':''}">${+r.quality_score}</span>`, {term:'quality_score', map:1, ref:50, long:'Investor score'}),
    C('market_cap','Mkt cap','Company', r=>r.market_cap, r=>capM(r.market_cap), {term:'market_cap'}),
    C('short_pct_float','Short %','Company', r=>r.short_pct_float, r=>r.short_pct_float==null?'<span class="mutc">—</span>':`<span class="${r.short_pct_float>=20?'amb':''}">${Number(r.short_pct_float).toFixed(1)}%</span>`, {term:'short_interest', map:1, long:'Short % of float'}),
    C('earnings','Earnings','Company', dte, r=>{ const d=dte(r); return d==null?'<span class="mutc">—</span>':`<span class="${d<=7?'vio':''}">${d===0?'today':d+'d'}</span>`; }, {term:'eps', long:'Days to earnings'}),
    C('upside','To target','Company', r=>r.target_mean&&r.price?(r.target_mean/r.price-1)*100:null, r=>pctCell(r.target_mean&&r.price?(r.target_mean/r.price-1)*100:null), {term:'analyst', map:1, ref:0, long:'Upside to analyst target %'}),
    C('unusual','Unusual opt','Company', opt('unusual_count'), r=>plain(opt('unusual_count')(r)), {term:'unusual_options', long:'Unusual option prints'}),
    C('risk_score','Risk','Company', r=>r.risk_score, r=>r.risk_score==null?'—':`<span class="${r.risk_score>=75?'neg':r.risk_score>=55?'amb':''}">${+r.risk_score}</span>`, {term:'risk_tier', map:1, long:'Risk score'}),
  ];
  const COL = Object.fromEntries(COLS.map(c=>[c.id,c]));
  const SETS = {
    Default:['rating','score','opportunity','coverage','risk_score','price','day_change_pct','spark','mentions','sources','social_sentiment','smart_money','quality_score','rsi','trend','short_pct_float','chg_1mo'],
    Research:['score','opportunity','coverage','risk_score','attention','quality_score','catalyst','earnings'],
    Crowd:['rating','score','day_change_pct','mentions','velocity','sources','social_sentiment','news_sentiment','streak','rel_volume','momentum'],
    Technical:['rating','score','price','day_change_pct','chg_5d','chg_1mo','spark','rsi','trend','vs_sma50','vs_sma200','from_high','rs_1m','rs_3m','atr_pct','rel_volume'],
    Business:['rating','score','quality_score','price','market_cap','sector','upside','smart_money','short_pct_float','earnings','chg_1mo'],
    Squeeze:['rating','score','risk_score','price','day_change_pct','short_pct_float','rel_volume','mentions','velocity','unusual','atr_pct','spark'],
  };
  const okCols = a => { const x=[...new Set((Array.isArray(a)?a:[]).filter(c=>COL[c]&&!COL[c].fixed))]; return x.length?x:null; };
  // app.js loads after the modules, so its `store` isn't there yet; same keys, same prefix
  const store = { get(k,d){ try{ const v=localStorage.getItem('sf_'+k); return v==null?d:JSON.parse(v); }catch{ return d; } },
    set(k,v){ try{ localStorage.setItem('sf_'+k, JSON.stringify(v)); }catch{} } };
  const st = {q:store.get('scQ',''), res:null, err:null, for:null, seq:0, view:store.get('scView','table'), sel:new Set(), open:new Set(), dense:store.get('scDense',false),
    cols:okCols(store.get('scCols',null))||SETS.Default.slice(), fields:null, lists:null, maps:store.get('scMaps',null)};
  const DEF_MAPS=[['score','quality_score'],['mentions','momentum']];
  if(!Array.isArray(st.maps)||st.maps.length!==2||!st.maps.every(m=>Array.isArray(m)&&COL[m[0]]?.map&&COL[m[1]]?.map)) st.maps=DEF_MAPS.map(m=>m.slice());

  // ============================================================= rows ======
  S.sortRows = rows => {
    const {col,dir}=STATE.sort, c=COL[col]||COL.score;
    return [...rows].map(r=>[c.get(r),r]).sort(([x,a],[y,b])=>{
      if(x==null||y==null) return x==null&&y==null ? 0 : x==null ? 1 : -1;       // unknowns sink whichever way you sort
      return (c.text ? dir*(''+x).localeCompare(''+y) : dir*(x-y)) || (b.score||0)-(a.score||0);
    }).map(p=>p[1]);
  };
  S.applyFilters = list => {
    const q=(STATE.filter||'').trim().toUpperCase(), chips=STATE.chips||{};
    return list.filter(r => (!q || r.ticker.includes(q) || (r.name||'').toUpperCase().includes(q) || (r.subs||[]).some(s=>s.toUpperCase().includes(q)))
      && (!STATE.minScore || r.score >= STATE.minScore) && (!STATE.ratingFilter || r.rating === STATE.ratingFilter)
      && (!STATE.srcFilter || (r.sources||[]).includes(STATE.srcFilter))
      && (!chips.spike || r.velocity_spike) && (!chips.smart || (r.smart_money||0) > 0.1)
      && (!chips.flow || (r.options?.unusual_count||0) > 0) && (!chips.mine || STATE.held.has(r.ticker) || STATE.watched.has(r.ticker))
      && (!chips.fresh || STATE.newSet.has(r.ticker)) && (!chips.earn || earningsSoon(r)));
  };
  // A screen looks at everything that was scored, degen plays included; without one the page shows the regular list.
  const pool = () => st.q && st.res ? [...STATE.recs, ...STATE.degen] : STATE.recs;
  function visible(){
    const all=pool(), hit=st.q&&st.res ? new Set(st.res.tickers) : null;
    return S.sortRows(S.applyFilters(hit ? all.filter(r=>hit.has(r.ticker)) : all));
  }

  // =========================================================== the page ====
  S.renderSignals = () => {
    if(!STATE.recs.length && !STATE.degen.length){ STATE.ctx=[]; V().innerHTML=`<div class="panel">${srcLine()}${emptyScan()}</div>`; return; }
    const typing = document.querySelector('#scShell :focus');
    if(!el('scShell') || (el('scShell')._for!==STATE.recs && !typing)) shell();
    if(st.for!==STATE.recs){                      // a new scan landed: judge the screen again
      st.for=STATE.recs; st.sel.clear(); st.fields=null; loadLists(); loadFields();
      api('/api/desk/streaks').then(d=>{ S.streaks=d.tickers||{}; if(STATE.view==='signals'&&(st.cols.includes('streak')||STATE.sort.col==='streak')) paint(); }).catch(()=>{});
      if(st.q) runScreen(st.q);
    }
    paint();
  };

  function shell(){
    const srcOpts=['reddit','apewisdom','stocktwits','news','x','tiktok','youtube'];
    V().innerHTML=`<div class="panel" id="scShell">${srcLine()}
      <div class="scq">
        <div class="scq-row"><span>${ic('search',15)}</span><div class="scq-in"><input id="scQ" spellcheck="false" autocomplete="off" maxlength="600" aria-label="Screen the signals" role="combobox" aria-expanded="false" aria-controls="scAc"
            placeholder="Screen: score > 60 and rsi < 50 and trend = up and not degen" value="${esc(st.q)}"><button class="clr" id="scClr" title="Clear the screen" aria-label="Clear the screen">${ic('x',13)}</button></div>
          <button class="sm" id="scSave">${ic('plus',13)} Save screen</button><button class="sm ghost" id="scHelp">${ic('help',13)} Fields</button></div>
        <div id="scMsg"></div></div>
      <div class="toolbar">
        <input type="search" id="fQ" placeholder="Filter ticker, name or sub…" value="${esc(STATE.filter)}" style="min-width:170px;width:190px">
        <label class="chk" style="font-size:12px">Min score <input type="range" id="fS" min="0" max="100" step="5" value="${+STATE.minScore||0}" style="width:100px"> <span class="mutc num" id="fSv" style="width:18px">${+STATE.minScore||0}</span></label>
        <select id="fR" aria-label="Rating"><option value="">All ratings</option>${['Strong Buy','Buy','Watch','Neutral','Avoid'].map(r=>`<option>${r}</option>`).join('')}</select>
        <select id="fSrc" aria-label="Source"><option value="">Any source</option>${srcOpts.map(s=>`<option value="${s}">Seen on ${PLAT[s]||s}</option>`).join('')}</select>
        <span class="mutc" id="scCount"></span><button class="sm ghost" id="scClear" onclick="clearFilters()">Clear filters</button><span class="sc-tools"><span class="segs sm" id="scView"><button class="seg" data-v="table">Table</button><button class="seg" data-v="map">Map</button></span>
        <button class="sm" id="scCols">${ic('layers',13)} Columns</button><button class="sm" id="scDense" title="Row height"></button>
        <button class="sm" id="scCsv" title="Download the rows and columns you see">${ic('download',13)} CSV</button></span></div>
      <details id="scMore" ${store.get('scMore',false)?'open':''}>
        <summary>Saved screens, presets &amp; quick filters <span id="scActive"></span></summary>
        <div class="scq-pre" id="scPre"></div>
        <div class="chipbar" id="scChips"></div>
      </details><div id="scSel"></div><div id="scBody"></div></div>`;
    el('scMore').ontoggle=e=>store.set('scMore',e.currentTarget.open);
    el('scShell')._for=STATE.recs;
    el('fR').value=STATE.ratingFilter||''; el('fSrc').value=STATE.srcFilter||'';
    let pT; const paintSoon=()=>{ clearTimeout(pT); pT=setTimeout(()=>{ if(el('fQ')) paint(); }, 100); };   // up to 250 rows per repaint
    el('fQ').oninput=e=>{ STATE.filter=e.target.value; paintSoon(); };
    el('fS').oninput=e=>{ STATE.minScore=+e.target.value; el('fSv').textContent=STATE.minScore; paintSoon(); };
    el('fS').onchange=persistFilters;
    el('fR').onchange=e=>{ STATE.ratingFilter=e.target.value; persistFilters(); paint(); };
    el('fSrc').onchange=e=>{ STATE.srcFilter=e.target.value; persistFilters(); paint(); };
    el('scView').onclick=e=>{ const b=e.target.closest('[data-v]'); if(!b) return; st.view=b.dataset.v; store.set('scView',st.view); paint(); };
    el('scCols').onclick=columnsModal; el('scCsv').onclick=()=>exportCsv(visible());
    el('scDense').onclick=()=>{ st.dense=!st.dense; store.set('scDense',st.dense); paint(); };
    el('scChips').onclick=e=>{ const b=e.target.closest('[data-c]'); if(b) toggleChip(b.dataset.c); };
    el('scHelp').onclick=helpModal; el('scSave').onclick=()=>saveModal();
    el('scClr').onclick=()=>{ setQuery(''); el('scQ').focus(); };
    bindQuery(); paintLists(); paintMsg();
  }

  let lastW=0;
  addEventListener('resize', ()=>{ clearTimeout(lastW); lastW=setTimeout(fitExpansions,120); });
  function fitExpansions(){ const b=document.querySelector('#scBody .scroll'); if(b) b.querySelectorAll('.sc-x .in').forEach(x=>x.style.width=b.clientWidth+'px'); }

  function paint(){
    if(!el('scShell')) return;
    const rows=visible(), chips=STATE.chips||{}, screened=st.q&&st.res;
    STATE.ctx=rows.map(r=>r.ticker);
    // controls can be changed from outside (Clear, a restored session)
    if(document.activeElement!==el('fQ')) el('fQ').value=STATE.filter||'';
    el('fS').value=STATE.minScore||0; el('fSv').textContent=STATE.minScore||0; el('fR').value=STATE.ratingFilter||''; el('fSrc').value=STATE.srcFilter||'';
    const active=STATE.filter||STATE.minScore||STATE.ratingFilter||STATE.srcFilter||Object.values(chips).some(Boolean);
    el('scCount').textContent=`${rows.length} of ${screened?st.res.tickers.length+' matches':STATE.recs.length}`;
    el('scClear').hidden=!active;
    el('scActive').textContent=QUICK_CHIPS.filter(([k])=>chips[k]).map(([,i,l])=>l).join(' · ');
    el('scView').querySelectorAll('.seg').forEach(b=>b.classList.toggle('on',b.dataset.v===st.view));
    el('scDense').textContent=st.dense?'Roomy rows':'Compact rows';
    el('scChips').innerHTML=QUICK_CHIPS.map(([k,i,l])=>`<button class="qchip ${chips[k]?'on':''}" data-c="${k}" aria-pressed="${!!chips[k]}">${ic(i,12)} ${l}</button>`).join('');
    paintSel();
    if(st.view==='map') return paintMap(rows);
    paintTable(rows, screened);
  }
  S.paint = paint;

  function paintTable(rows, screened){
    const cols=[COL.ticker, ...st.cols.map(c=>COL[c])], sort=STATE.sort;
    const th=cols.map(c=>`<th class="${c.fixed?'c1':''}" data-s="${c.id}" title="${esc(c.long||c.label)}" aria-sort="${sort.col===c.id?(sort.dir<0?'descending':'ascending'):'none'}">${c.label}${c.term?Q(c.term):''}${sort.col===c.id?(sort.dir<0?' ▾':' ▴'):''}</th>`).join('');
    const row=r=>{ const x=st.open.has(r.ticker);
      return `<tr class="click${st.sel.has(r.ticker)?' sel':''}" data-tk="${esc(r.ticker)}" onclick="openTicker(${tkArg(r.ticker)})">
        <td class="c0"><input type="checkbox" ${st.sel.has(r.ticker)?'checked':''} aria-label="Select ${esc(r.ticker)}"><button class="${x?'on':''}" aria-expanded="${x}" title="Why this score" aria-label="Details for ${esc(r.ticker)}">${ic('right',13)}</button></td>
        <td class="c1"><span class="tk">${esc(r.ticker)}</span>${r.is_degen?`<span class="bdg" style="background:var(--loss-t);color:var(--loss-txt)" title="Degen play: ${esc(r.risk_tier)} risk">degen</span>`:''}${badges(r)}${r.name?`<span class="nm">${esc(r.name)}</span>`:''}</td>
        ${cols.slice(1).map(c=>`<td class="num">${c.html(r)}</td>`).join('')}</tr>${x?`<tr class="sc-x" data-x="${esc(r.ticker)}"><td colspan="${cols.length+1}"><div class="in"></div></td></tr>`:''}`; };
    const none=screened&&!st.res.tickers.length ? 'Nothing in this scan passes the screen. The counts above show which condition cuts the most.' : 'Nothing matches those filters. <button class="sm" onclick="clearFilters()">Clear filters</button>';
    const old=document.querySelector('#scBody .scroll'), keep=old?[old.scrollTop,old.scrollLeft]:null;
    // expanded panels hold state (tab, sliders), so they move into the new table rather than being rebuilt
    const panels=new Map([...document.querySelectorAll('#scBody .sc-x')].map(t=>[t.dataset.x, t.querySelector('.in')]));
    const allSel=rows.length&&rows.every(r=>st.sel.has(r.ticker));
    el('scBody').innerHTML=`<div class="scroll"><table class="sct${st.dense?' dense':''}"><thead><tr><th class="c0"><input type="checkbox" id="scAll" ${allSel?'checked':''} aria-label="Select every row"></th>${th}</tr></thead>
      <tbody>${rows.map(row).join('')||`<tr><td colspan="${cols.length+1}"><div class="empty">${none}</div></td></tr>`}</tbody></table></div>`;
    const box=document.querySelector('#scBody .scroll');
    box.querySelectorAll('.sc-x').forEach(t=>{ const p=panels.get(t.dataset.x), slot=t.querySelector('.in');
      if(p && p._for===STATE.recs) slot.replaceWith(p); else { slot._for=STATE.recs; mountExplain(slot, t.dataset.x); } });
    fitExpansions();
    if(keep){ box.scrollTop=keep[0]; box.scrollLeft=keep[1]; }
    box.querySelector('thead').onclick=e=>{ if(e.target.id==='scAll'){ rows.forEach(r=>e.target.checked?st.sel.add(r.ticker):st.sel.delete(r.ticker)); return paint(); }
      const h=e.target.closest('th[data-s]'); if(!h) return; const c=h.dataset.s, s=STATE.sort;
      if(COL[c].text && s.col!==c){ s.dir=1; s.col=c; persistFilters(); paint(); } else setSort(c); };
    // capture, so a click on the checkbox or arrow never reaches the row's own onclick
    box.querySelector('tbody').addEventListener('click', e=>{
      if(e.target.closest('.sc-x')) return;
      const c0=e.target.closest('.c0'); if(!c0) return; e.stopPropagation();
      const tk=c0.parentElement.dataset.tk;
      if(e.target.closest('button')){ st.open.has(tk)?st.open.delete(tk):st.open.add(tk); paint(); return; }
      if(e.target.tagName!=='INPUT') return;
      e.target.checked?st.sel.add(tk):st.sel.delete(tk); c0.parentElement.classList.toggle('sel',e.target.checked); paintSel(); }, true);
  }

  // ------------------------------------------------------------ selection ---
  function paintSel(){
    const b=el('scSel'); if(!b) return; const t=[...st.sel];
    if(!t.length){ b.innerHTML=''; return; }
    const fresh=t.filter(x=>!STATE.watched.has(x));
    b.innerHTML=`<div class="sc-sel"><b>${t.length} selected</b><span class="mutc ell" style="max-width:360px">${esc(t.join(', '))}</span>
      <button class="sm" data-a="cmp" ${t.length<2?'disabled title="Pick at least two"':''}>Compare${t.length>5?' first 5':''}</button>
      <button class="sm" data-a="watch" ${fresh.length?'':'disabled title="Already on your watchlist"'}>${ic('watch',13)} Watch${fresh.length&&fresh.length<t.length?` ${fresh.length} new`:''}</button>
      <button class="sm" data-a="csv">${ic('download',13)} CSV</button><button class="sm ghost" data-a="x">Clear</button></div>`;
    b.onclick=async e=>{ const a=e.target.closest('[data-a]')?.dataset.a; if(!a) return;
      if(a==='x'){ st.sel.clear(); paint(); }
      if(a==='csv') exportCsv(visible().filter(r=>st.sel.has(r.ticker)));
      if(a==='cmp') SF.desk?.compare?.(t.slice(0,5));
      if(a==='watch'){ e.target.disabled=true; let ok=0;          // names already watched are skipped: re-adding would wipe their target and note
        for(const x of fresh){ try{ await post('/api/watchlist/add',{ticker:x}); STATE.watched.add(x); ok++; }catch{} }
        STATE.watchN=STATE.watched.size; updateCounts(); toast(ok===fresh.length?`${plural(ok,'ticker')} added to your watchlist`:`Added ${ok} of ${fresh.length}. Try the rest again.`); paint(); } };
  }

  function exportCsv(rows){
    if(!rows.length){ toast('No rows to export.'); return; }
    const cols=[COL.ticker, ...st.cols.map(c=>COL[c])];
    const cell=v=>{ if(v==null) return ''; if(typeof v==='number') return String(+v.toFixed(4)); let s=String(v); if(/^[=+\-@\t\r]/.test(s)) s="'"+s;     // stops a spreadsheet from running it as a formula
      return /[",\n]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s; };
    const text=[['Ticker','Name',...cols.slice(1).map(c=>c.long||c.label)].map(cell).join(','), ...rows.map(r=>[r.ticker,r.name,...cols.slice(1).map(c=>(c.csv||c.get)(r))].map(cell).join(','))].join('\r\n');
    const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob(['\ufeff'+text],{type:'text/csv'})); a.download='stockfinder_signals.csv'; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),4000);
    toast(`Exported ${plural(rows.length,'row')} and ${cols.length} columns`);
  }

  function columnsModal(){
    const mine=()=>{ const m=store.get('scSets',{}); return m&&typeof m==='object'&&!Array.isArray(m)?m:{}; };
    const draw=()=>{
      const groups=[...new Set(COLS.map(c=>c.group))], m=mine();
      modal(`<div class="panel-h"><h2>Columns</h2><span class="spacer"></span><button class="sm" onclick="closeModal()">Done</button></div>
        <div class="scq-pre" style="padding:12px 18px 8px">${Object.keys(SETS).map(k=>`<button class="scp" data-set="${esc(k)}">${esc(k)}</button>`).join('')}${Object.keys(m).map(k=>`<button class="scp mine" data-my="${esc(k)}">${esc(k)}</button><button class="sm ghost" data-del="${esc(k)}" title="Delete this set" aria-label="Delete ${esc(k)}" style="padding:2px 5px">${ic('x',11)}</button>`).join('')}</div>
        <div class="scord">${st.cols.map((c,i)=>`<span>${esc(COL[c].label)}<button data-mv="${i}" data-d="-1" aria-label="Move left" ${i?'':'disabled'}>${ic('left',11)}</button><button data-mv="${i}" data-d="1" aria-label="Move right" ${i<st.cols.length-1?'':'disabled'}>${ic('right',11)}</button></span>`).join('')}</div>
        <div class="sccol" style="max-height:44vh;overflow:auto">${groups.map(g=>`<h5>${g}</h5>${COLS.filter(c=>c.group===g&&!c.fixed).map(c=>`<label class="chk"><input type="checkbox" data-c="${c.id}" ${st.cols.includes(c.id)?'checked':''}><span class="ell">${esc(c.long||c.label)}</span></label>`).join('')}`).join('')}</div>
        <div class="toolbar" style="border-top:1px solid var(--line)"><input id="scSetN" maxlength="24" placeholder="Name this set" style="flex:1"><button class="sm" id="scSetS">Save as a set</button></div>`);
      const b=el('scMod'), set=c=>{ const ok=okCols(c); if(!ok){ toast('Keep at least one column.'); draw(); return; } st.cols=ok; store.set('scCols',st.cols); paint(); draw(); };
      b.onclick=e=>{ const t=e.target.closest('[data-set],[data-my],[data-del],[data-mv]'); if(!t) return; const d=t.dataset;
        if(d.set) set(SETS[d.set].slice()); else if(d.my) set(mine()[d.my]);
        else if(d.del){ const x=mine(); delete x[d.del]; store.set('scSets',x); draw(); }
        else if(d.mv){ const i=+d.mv, j=i+ +d.d, c=st.cols.slice(); if(c[j]===undefined) return; [c[i],c[j]]=[c[j],c[i]]; set(c); } };
      b.onchange=e=>{ const c=e.target.dataset?.c; if(!c) return; const y=b.querySelector('.sccol').scrollTop; set(e.target.checked?[...st.cols,c]:st.cols.filter(x=>x!==c)); b.querySelector('.sccol').scrollTop=y; };
      el('scSetS').onclick=()=>{ const n=el('scSetN').value.trim(); if(!n){ el('scSetN').focus(); return; } const x=mine(); x[n]=st.cols.slice(); store.set('scSets',x); toast(`Saved “${n}”`); draw(); };
    };
    draw();
  }

  // =========================================================== screener ====
  async function loadFields(){ try{ st.fields=await rawApi('/api/screen/fields'); }catch{ st.fields=null; } }
  async function loadLists(){ try{ st.lists=await rawApi('/api/screen/saved'); paintLists(); }catch{} }
  function paintLists(){
    const b=el('scPre'); if(!b||!st.lists) return;
    const chip=(s,mine)=>`<button class="scp ${mine?'mine':''} ${st.q===s.q?'on':''} ${s.count?'':'zero'}" data-id="${esc(s.id)}" title="${esc((s.error?'This screen no longer works: '+s.error:s.why||'')+(s.why||s.error?'\n':'')+s.q)}">${esc(s.name)} <b>${s.count??'!'}</b></button>`;
    b.innerHTML=`${(st.lists.saved||[]).map(s=>chip(s,true)).join('')}${(st.lists.saved||[]).length?`<button class="sm ghost" id="scMan" style="padding:2px 8px;font-size:12px">Manage</button>`:''}${(st.lists.presets||[]).map(s=>chip(s,false)).join('')}`;
    b.onclick=e=>{ if(e.target.closest('#scMan')) return manageModal(); const id=e.target.closest('[data-id]')?.dataset.id; if(!id) return;
      const s=[...st.lists.saved,...st.lists.presets].find(x=>x.id===id); if(s) setQuery(st.q===s.q?'':s.q); };
  }
  function setQuery(q){ if(el('scQ')) el('scQ').value=q; closeAc(); runScreen(q); }

  async function runScreen(q){
    q=q.trim(); const my=++st.seq;
    if(!q){ st.q=''; st.res=st.err=null; store.set('scQ',''); paintMsg(); paintLists(); paint(); return; }
    let d; try{ d=await rawApi('/api/screen/run?q='+encodeURIComponent(q)); }
    catch(e){ if(my===st.seq){ st.err={msg:'Could not run the screen: '+e.message}; paintMsg(q); } return; }
    if(my!==st.seq) return;
    if(!d.ok){ st.err=d.error; paintMsg(q); return; }       // keep the last good result on screen while a condition is half typed
    st.q=q; st.res=d; st.err=null; store.set('scQ',q);
    paintMsg(); paintLists(); paint();
  }
  function paintMsg(q){
    const b=el('scMsg'), inp=el('scQ'); if(!b) return;
    const half=st.err&&el('scAc')&&(st.err.pos??0)+(st.err.length||1)>=inp.value.trimEnd().length;      // still being typed, not wrong yet
    inp.classList.toggle('bad',!!st.err&&!half); el('scClr').hidden=!inp.value;
    if(half){ b.innerHTML=`<div class="scq-sum">${st.q?`Still showing: <code>${esc(st.q)}</code>`:'Keep typing, or pick from the list.'}</div>`; return; }
    if(st.err){
      const e=st.err, t=q||inp.value, p=Math.min(e.pos??0,t.length), len=e.length||1;
      b.innerHTML=`<div class="scq-err">${e.pos!=null&&t?`<pre>${esc(t.slice(0,p))}<u>${esc(t.slice(p,p+len))||'&nbsp;'}</u>${esc(t.slice(p+len))}</pre>`:''}${esc(e.msg)}${st.q?` <span class="mutc">Still showing: ${esc(st.q)}</span>`:''}</div>`; return; }
    const d=st.res; if(!d||!st.q){ b.innerHTML=''; return; }
    const names=(a,n=8)=>a.slice(0,n).map(t=>`<a href="#" onclick="openTicker(${tkArg(t)});return false">${esc(t)}</a>`).join(', ')+(a.length>n?` +${a.length-n}`:'');
    const fun=d.funnel.length>1?d.funnel.map(f=>`<span class="scf" title="${esc(`${f.pass} pass, ${f.fail} fail, ${f.unknown} unknown (number missing). ${f.left} rows are left after this condition.`)}"><code>${esc(f.text)}</code><i><u style="width:${d.total?f.pass/d.total*100:0}%"></u></i>${f.pass}${f.unknown?` <span class="amb">${f.unknown} unknown</span>`:''}</span>`).join(''):'';
    b.innerHTML=`<div class="scq-sum"><span><b>${d.count}</b> of ${d.total} scored tickers match${d.degen_count?`, ${plural(d.degen_count,'degen play')} among them`:''}</span>${fun}</div>
      ${d.warnings.length?`<div class="scq-sum amb">${d.warnings.map(esc).join(' ')}</div>`:''}
      ${d.missing.length||d.near.length||(d.entered||[]).length||(d.left||[]).length?`<div class="scq-sum" style="margin-top:6px">
        ${(d.entered||[]).length?`<span>New since last scan: ${names(d.entered)}</span>`:''}${(d.left||[]).length?`<span>Dropped out: ${names(d.left)}</span>`:''}
        ${d.near.length?`<span title="${esc(d.near.map(x=>`${x.ticker}: ${x.clause}${x.unknown?' (number missing)':''}`).join('\n'))}">One condition short: ${names(d.near.map(x=>x.ticker),6)}</span>`:''}
        ${d.missing.length?`<span>${T('screen_missing','Missing data')}: ${d.missing.slice(0,4).map(m=>`${esc(m.label)} for ${m.n}`).join(', ')}. Those rows can't pass that condition.</span>`:''}</div>`:''}`;
  }

  // -------------------------------------------------------- autocomplete ----
  let ac={items:[], i:-1, from:0};
  const WORD=/[A-Za-z_][\w.]*$/, CMP=['<','<=','>','>=','=','!=','==','<>','contains','~'];
  function suggest(text){
    const fs=st.fields?.fields; if(!fs) return null;
    const by={}; fs.forEach(f=>{ by[f.key]=f; f.aliases.forEach(a=>by[a]=f); });
    if((text.match(/"/g)||[]).length%2) return null;               // inside quotes
    const part=(WORD.exec(text)||[''])[0], head=text.slice(0,text.length-part.length), from=head.length, p=part.toLowerCase();
    const toks=head.toLowerCase().match(/"[^"]*"|<=|>=|!=|<>|==|[<>=~(),+*\/-]|[\w.$%]+/g)||[], last=toks.at(-1);
    const fieldItem=f=>({t:f.key, d:f.label+(f.desc?` · ${f.desc}`:''), e:f.known===0?'no data in this scan':f.min!=null?`${big2(f.min)} to ${big2(f.max)}${f.known<f.of?` · ${f.known}/${f.of} known`:''}`:f.type==='bool'?'yes / no':f.choices.length?f.choices.slice(0,3).join(', '):'' });
    const fields=()=>{ const hit=fs.map(f=>{ const ns=[f.key,...f.aliases]; const r=!p?1:ns.some(n=>n===p)?4:ns.some(n=>n.startsWith(p))?3:f.label.toLowerCase().includes(p)?2:ns.some(n=>n.includes(p))?1:0; return [r,f]; }).filter(x=>x[0]); return hit.sort((a,b)=>b[0]-a[0]).map(x=>fieldItem(x[1])); };
    const words=(l,desc)=>l.filter(w=>w.startsWith(p)&&w!==p).map(w=>({t:/\s/.test(w)?w:w, d:desc?.[w]||''}));
    const pend=()=>{ for(let i=toks.length-1;i>=0;i--){ if(['and','or','not'].includes(toks[i])) return null; if(by[toks[i]]) return by[toks[i]]; } return null; };
    const inList=()=>{ const o=toks.lastIndexOf('('); return o>0&&toks[o-1]==='in'&&!toks.slice(o).includes(')'); };
    if(!last || ['and','or','not'].includes(last) || (last==='(' && !inList())){
      const b=pend(); return {from, items:fields().concat(p&&'not'.startsWith(p)&&last!=='not'?[{t:'not',d:'the opposite of what follows'}]:[])}; }
    if(CMP.includes(last) || inList() || last==='between'){
      const f=pend(); if(!f) return null;
      if(f.choices.length) return {from, items:words(f.choices)};
      return p ? {from, items:fields().filter(x=>by[x.t].type==='num')} : {from, items:[], hint:f.min!=null?`${f.label}: ${big2(f.min)} to ${big2(f.max)} in this scan, median ${big2(f.med)}`:''}; }
    if(['+','-','*','/'].includes(last)) return {from, items:fields().filter(x=>by[x.t].type==='num')};
    const f=by[last];
    if(f && !CMP.includes(toks.at(-2))){
      const ops=f.type==='num'?['<','<=','>','>=','=','between','in (','is missing']:f.type==='bool'?['and','or','= no']:f.type==='text'?[...(f.ordered?['>=','<=']:[]),'=','!=','in (','contains']:['=','!=','in (','contains'];
      return {from, items:ops.filter(o=>o.startsWith(p)).map(o=>({t:o, d:({between:'between 30 and 50','in (':'any of a list','is missing':'rows without this number',contains:'part of the text'})[o]||''}))}; }
    if(last==='is') return {from, items:words(['missing','known'])};
    return {from, items:words(['and','or'])};
  }
  const big2=v=>v==null?'—':Math.abs(v)>=1e4?big(v):String(+Number(v).toFixed(2));
  function closeAc(){ const had=el('scAc'); had?.remove(); if(had&&st.err) paintMsg(); ac.items=[]; ac.i=-1; el('scQ')?.setAttribute('aria-expanded','false'); }
  function drawAc(){
    const inp=el('scQ'); if(!inp||document.activeElement!==inp) return closeAc();
    const s=suggest(inp.value.slice(0,inp.selectionStart)); el('scAc')?.remove(); ac.i=-1; ac.items=s?.items?.slice(0,60)||[]; ac.from=s?.from||0;
    if(!ac.items.length && !s?.hint){ inp.setAttribute('aria-expanded','false'); return; }
    const r=inp.getBoundingClientRect(), b=document.createElement('div'); b.id='scAc'; b.className='sc-ac'; b.setAttribute('role','listbox');
    b.innerHTML=ac.items.map((x,i)=>`<div role="option" data-i="${i}"><code>${esc(x.t)}</code><span class="ell">${esc(x.d)}</span><em>${esc(x.e||'')}</em></div>`).join('')||`<span style="display:block;padding:5px 10px;font-size:12.5px">${esc(s.hint)}</span>`;
    b.style.left=Math.max(8,Math.min(r.left+Math.min(ac.from*8.1,r.width-360), innerWidth-650))+'px'; b.style.top=(r.bottom+5)+'px'; b.style.maxHeight=Math.max(120,Math.min(330,innerHeight-r.bottom-20))+'px';
    b.onmousedown=e=>{ e.preventDefault(); const i=e.target.closest('[data-i]')?.dataset.i; if(i!=null) pick(+i); };
    document.body.appendChild(b); inp.setAttribute('aria-expanded','true');
  }
  function pick(i){
    const inp=el('scQ'), x=ac.items[i]; if(!x) return; const at=inp.selectionStart, tail=inp.value.slice(at), ins=x.t+(x.t.endsWith('(')?'':' ');
    inp.value=inp.value.slice(0,ac.from)+ins+tail.replace(/^\s+/,''); inp.setSelectionRange(ac.from+ins.length,ac.from+ins.length); inp.focus(); queue(); drawAc();
  }
  let qT=null; const queue=()=>{ clearTimeout(qT); qT=setTimeout(()=>runScreen(el('scQ')?.value||''),260); };
  function bindQuery(){
    const inp=el('scQ');
    inp.oninput=()=>{ el('scClr').hidden=!inp.value; queue(); drawAc(); };
    inp.onfocus=()=>{ if(st.fields) drawAc(); else loadFields().then(drawAc); }; inp.onclick=drawAc; inp.onblur=closeAc;
    inp.onkeydown=e=>{ const n=ac.items.length;
      if((e.key==='ArrowDown'||e.key==='ArrowUp')&&n){ e.preventDefault(); ac.i=(ac.i+(e.key==='ArrowDown'?1:-1)+n)%n; const d=[...el('scAc').querySelectorAll('[data-i]')]; d.forEach((x,i)=>x.classList.toggle('on',i===ac.i)); d[ac.i]?.scrollIntoView({block:'nearest'}); }
      else if(e.key==='Tab'&&n&&!e.shiftKey&&(ac.i>=0||WORD.test(inp.value.slice(0,inp.selectionStart)))){ e.preventDefault(); pick(Math.max(0,ac.i)); }
      else if(e.key==='Enter'){ e.preventDefault(); if(ac.i>=0) pick(ac.i); else { closeAc(); clearTimeout(qT); runScreen(inp.value); } }
      else if(e.key==='Escape'&&el('scAc')){ e.stopPropagation(); closeAc(); } };
  }
  addEventListener('scroll', e=>{ if(el('scAc')&&!el('scAc').contains(e.target)&&e.target!==el('scQ')) closeAc(); }, true);

  function saveModal(s){
    const q=s?s.q:(el('scQ')?.value||'').trim(); if(!q){ toast('Type a screen first.'); el('scQ')?.focus(); return; }
    modal(`<div class="panel-h"><h2>${s?'Edit screen':'Save this screen'}</h2></div><form class="pad" id="scF" style="display:grid;gap:12px"><label class="f">Name<input id="scN" maxlength="60" value="${esc(s?.name||'')}" required></label>
      <label class="f">Conditions<input id="scQ2" maxlength="600" value="${esc(q)}" style="font-family:var(--f-mono)" spellcheck="false" required></label><div class="scq-err" id="scSE"></div>
      <div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="sm ghost" onclick="closeModal()">Cancel</button><button class="sm primary">Save</button></div></form>`);
    el('scN').focus();
    el('scF').onsubmit=async e=>{ e.preventDefault(); const body={name:el('scN').value, q:el('scQ2').value}; if(s) body.id=s.id;
      try{ const r=await post('/api/screen/saved',body); if(r.error) throw new Error(r.error); closeModal(); toast(`Saved “${r.screen.name}”`); if(!s) setQuery(r.screen.q); loadLists(); }
      catch(x){ el('scSE').textContent=x.message; } };
  }
  function manageModal(){
    const l=st.lists?.saved||[];
    modal(`<div class="panel-h"><h2>Your screens</h2><span class="spacer"></span><button class="sm" onclick="closeModal()">Done</button></div><div style="max-height:60vh;overflow:auto"><table><tbody>${l.map(s=>`<tr><td><b>${esc(s.name)}</b><div class="mutc" style="font:12px var(--f-mono);white-space:normal">${esc(s.q)}</div>${s.error?`<div class="neg" style="font-size:12px;white-space:normal">${esc(s.error)}</div>`:''}</td><td class="num">${s.count??'—'}</td><td><button class="sm" data-e="${esc(s.id)}">Edit</button> <button class="sm danger" data-d="${esc(s.id)}">Delete</button></td></tr>`).join('')||'<tr><td class="empty">No saved screens yet.</td></tr>'}</tbody></table></div>`);
        el('scMod').onclick=async e=>{ const d=e.target.dataset||{}; if(d.e) return saveModal(l.find(s=>s.id===d.e));
      if(d.d){ const s=l.find(x=>x.id===d.d); try{ await api('/api/screen/saved/'+encodeURIComponent(d.d),{method:'DELETE'}); }catch(x){ toast(x.message); return; } await loadLists(); manageModal();
        toast(`Deleted “${s.name}”`, 6000, {label:'Undo', run:async()=>{ await post('/api/screen/saved',{name:s.name,q:s.q}); loadLists(); closeModal(); }}); } };
  }
  async function helpModal(){
    if(!st.fields) await loadFields(); const fs=st.fields?.fields||[]; if(!fs.length){ toast('Could not load the field list.'); return; }
    modal(`<div class="panel-h"><h2>What you can screen on</h2><span class="spacer"></span><button class="sm" onclick="closeModal()">Done</button></div>
      <div class="pad" style="font-size:13px;line-height:1.6"><p style="margin-top:0">Join conditions with <code>and</code>, <code>or</code>, <code>not</code> and brackets. Numbers take <code>10b</code>, <code>500m</code> and <code>20%</code>, and you can do maths: <code>velocity > 2</code>.</p>
      <p>Also: <code>rsi between 30 and 50</code>, <code>sector in (tech, energy)</code>, <code>name contains "bank"</code>, <code>rating >= buy</code>, <code>short is missing</code>.</p>
      <p class="mutc" style="margin-bottom:0">A row with a missing number never passes a condition on it, with or without <code>not</code>.</p></div>
      <div style="max-height:46vh;overflow:auto"><table><tbody>${[...new Set(fs.map(f=>f.group))].map(g=>`<tr><td colspan="3" class="mutc" style="font-weight:600">${esc(g)}</td></tr>`+fs.filter(f=>f.group===g).map(f=>`<tr class="click" data-k="${esc(f.key)}"><td><code>${esc(f.key)}</code></td><td style="white-space:normal">${esc(f.label)}${f.desc?`<div class="mutc" style="font-size:12px">${esc(f.desc)}</div>`:''}</td><td class="mutc num" style="font-size:12px">${f.min!=null?`${big2(f.min)} to ${big2(f.max)}`:f.known===0?'no data':esc(f.choices.slice(0,4).join(', '))}</td></tr>`).join('')).join('')}</tbody></table></div>`);
        el('scMod').onclick=e=>{ const k=e.target.closest('[data-k]')?.dataset.k; if(!k) return; closeModal(); const i=el('scQ'); if(!i) return; const v=i.value.trim(); i.value=(v?v+(/(\band|\bor|\bnot|\()$/i.test(v)?' ':' and '):'')+k+' '; i.focus(); i.setSelectionRange(i.value.length,i.value.length); drawAc(); };
  }

  // ================================================================ map ====
  const MAPS=[['Score vs investor score','score','quality_score',['Good business, quiet','Good business, high score','Weak business, quiet','High score, weak business']],
    ['Mentions vs momentum','mentions','momentum'], ['RSI vs strength','rsi','rs_1m',['Leading, not stretched','Leading and stretched','Lagging and washed out','Stretched but lagging']],
    ['Velocity vs price','velocity','day_change_pct',['Quiet, price up','Louder, price up','Quiet, price down','Louder, price down']], ['Short interest vs volume','short_pct_float','rel_volume']];
  function paintMap(rows){
    const ms=COLS.filter(c=>c.map), opts=v=>ms.map(c=>`<option value="${c.id}" ${v===c.id?'selected':''}>${esc(c.long||c.label)}</option>`).join('');
    el('scBody').innerHTML=`<div class="scm">${[0,1].map(i=>`<div data-m="${i}"><div class="ctl">
        <select data-p aria-label="View"><option value="">Custom</option>${MAPS.map((m,j)=>`<option value="${j}" ${m[1]===st.maps[i][0]&&m[2]===st.maps[i][1]?'selected':''}>${m[0]}</option>`).join('')}</select>
        <label>Across <select data-x>${opts(st.maps[i][0])}</select></label><label>Up <select data-y>${opts(st.maps[i][1])}</select></label></div><div class="ch"></div><div class="mutc nt" style="font-size:12px;margin-top:6px"></div></div>`).join('')}</div>`;
    [0,1].forEach(i=>{ const box=el('scBody').querySelector(`[data-m="${i}"]`);
      const save=()=>{ store.set('scMaps',st.maps); paintMap(visible()); };
      box.querySelector('[data-p]').onchange=e=>{ if(e.target.value==='') return; const m=MAPS[+e.target.value]; st.maps[i]=[m[1],m[2]]; save(); };
      box.querySelector('[data-x]').onchange=e=>{ st.maps[i][0]=e.target.value; save(); }; box.querySelector('[data-y]').onchange=e=>{ st.maps[i][1]=e.target.value; save(); };
      const [X,Y]=st.maps[i].map(c=>COL[c]), known=rows.filter(r=>X.get(r)!=null&&Y.get(r)!=null), gone=rows.length-known.length;
      SFViz.scatter(box.querySelector('.ch'), {height:440, xLabel:X.long||X.label, yLabel:Y.long||Y.label, x0:X.ref, y0:Y.ref, quads:MAPS.find(m=>m[1]===X.id&&m[2]===Y.id)?.[3]||[], empty:'No ticker has both numbers.',
        points:known.map(r=>({x:X.get(r), y:Y.get(r), label:r.ticker, color:r.is_degen?'var(--loss)':RATE_COL[r.rating]||'var(--mut)', r:st.sel.has(r.ticker)?8:5.5, onclick:()=>openTicker(r.ticker),
          tip:`<b>${esc(r.ticker)}</b> ${esc(r.is_degen?'Degen, '+r.risk_tier:r.rating||'')}<div>${esc(X.long||X.label)} <b>${n1(X.get(r))}</b></div><div>${esc(Y.long||Y.label)} <b>${n1(Y.get(r))}</b></div>`}))});
      box.querySelector('.nt').innerHTML=`${i===0?`<span class="vz-leg" style="display:inline-flex;margin:0 14px 0 0">${Object.entries(RATE_COL).map(([k,c])=>`<span><i style="background:${c};width:8px;height:8px"></i>${k}</span>`).join('')}${rows.some(r=>r.is_degen)?'<span><i style="background:var(--loss);width:8px;height:8px"></i>Degen</span>':''}</span>`:''}${gone?`${plural(gone,'ticker')} left out because a number is missing.`:''}`; });
  }

  // ======================================================= why this score ==
  const loaders=`<span class="loader"></span> <span class="mutc">working it out…</span>`;
  // mountExplain(box, ticker): the five-tab detail used by the row expansion and the drawer
  async function mountExplain(box, tk, narrow){
    box.classList.add('scx'); if(narrow) box.classList.add('narrow'); box.innerHTML=loaders;
    let d; try{ d=await rawApi('/api/screen/explain/'+encodeURIComponent(tk)); }catch(e){ box.innerHTML=`<span class="mutc">Couldn't load the breakdown: ${esc(e.message)}</span>`; return false; }
    if(!d.ok){ box.innerHTML=`<span class="mutc">${esc(d.reason||'No breakdown available.')}</span>`; return false; }
    const tabs=[['why','Why this score'],['if','What if'],['sim','Similar past setups'],['buzz','Chatter']];
    box.innerHTML=`<div class="scx-top"><span class="segs sm">${tabs.map(([k,l])=>`<button class="seg" data-t="${k}">${l}</button>`).join('')}</span>${d.demo?demoTag('demo history'):''}<span class="spacer"></span>${narrow?'':`<button class="sm ghost" data-open>Open ${esc(tk)}</button>`}</div><div class="bd"></div>`;
    const bd=box.querySelector('.bd'); let cur=0;
    const show=k=>{ const my=++cur, alive=()=>my===cur; box.querySelectorAll('.seg').forEach(b=>{ if(b.parentElement.parentElement.classList.contains('scx-top')) b.classList.toggle('on',b.dataset.t===k); });
      bd.innerHTML=''; ({why:whyTab, if:ifTab, sim:simTab, buzz:chatTab})[k](bd, d, tk, alive); };
    box.querySelector('.scx-top').onclick=e=>{ e.stopPropagation(); const t=e.target.closest('[data-t]'); if(t) show(t.dataset.t); if(e.target.closest('[data-open]')) openTicker(tk); };
    show('why'); return true;
  }

  function stack(parts, thresholds){
    return `<div class="scs" role="img" aria-label="${esc(parts.map(p=>`${p.label} ${p.points}`).join(', '))}">${parts.map(p=>`<i style="width:${p.points}%;background:${COMP_COL[p.key]}" title="${esc(`${p.label}: ${p.points} of ${p.max} points`)}"></i>`).join('')}</div>
      <div class="scs-t">${thresholds.map(([n,t])=>`<span style="left:${t}%">${t}<br>${esc(n)}</span>`).join('')}</div>`;
  }

  function whyTab(b, d, tk){
    const row=STATE.recs.find(r=>r.ticker===tk)||STATE.degen.find(r=>r.ticker===tk);
    const missing=new Set();
    if(row?.social_count===0) missing.add('social_sentiment');
    if(row?.news_count===0) missing.add('news_sentiment');
    if(row?.velocity_available===false) missing.add('mention_velocity');
    const gaps=d.parts.filter(p=>missing.has(p.key)).map(p=>p.label);
    const nx=d.next, g=d.gate, route=nx.routes.filter(r=>r.possible&&!missing.has(r.key)).slice(0,3);
    const gateTxt=g.state==='capped'?`<div class="warnbox callout">${ic('shield',13)} The score earns <b>${esc(g.from)}</b>, but the ${T('rating_cap','quality gate')} holds it at <b>${esc(g.to)}</b>. ${esc(g.reason)}.</div>`
      :g.state==='would_cap'?`<div class="warnbox callout">${ic('shield',13)} Even a Buy-level score would be held at Watch by the ${T('rating_cap','quality gate')}. ${esc(g.reason)}.</div>`
      :g.state==='clear'?`<p>${ic('check',12)} The ${T('rating_cap','quality gate')} has no objection, so the score alone sets the rating.</p>`:`<p>${esc(g.reason)}</p>`;
    b.innerHTML=`<div class="scx-2"><div>
        <h5>${T('score_points','Where the')} ${n1(d.score)} points come from</h5>${stack(d.parts,d.thresholds)}
        ${gaps.length?`<p class="callout infobox">No observation for <b>${esc(gaps.join(', '))}</b>. The signal uses 50 as a placeholder for each missing reading.</p>`:''}
        ${d.exact?'':`<div class="infobox callout" style="margin:0 0 10px">The scoring weights have changed since this scan (it stored ${n1(d.stored)}). These points use today's weights.</div>`}
        <div class="sce"><div class="hd"><span>Component</span><span>Reading, 50 is ${T('neutral_baseline','neutral')}</span><span class="r"></span><span class="r">Points</span><span class="r">vs neutral</span></div>
        ${d.parts.map(p=>`<div><span>${T(COMP_TERM[p.key],esc(p.label))}</span><span class="bar"><i style="width:${p.value}%;background:${COMP_COL[p.key]}"></i><u></u></span><span class="r">${p.value.toFixed(0)}</span><span class="r"><b>${p.points.toFixed(1)}</b> <span class="mutc">of ${p.max.toFixed(1)}</span></span><span class="r ${cls(p.vs_neutral)}">${s1(p.vs_neutral)}</span></div>`).join('')}
        <div style="border-top:1px solid var(--line);font-weight:650"><span>Total</span><span></span><span></span><span class="r">${n1(d.score)}</span><span class="r ${cls(d.score-50)}">${s1(d.score-50)}</span></div></div>
      </div><div>
        <h5>What moved since the last scan</h5><div class="wf"></div>
        <h5 style="margin-top:16px">Rating thresholds</h5>
        <p style="margin-top:0">${missing.has(d.drag.key)?'':`<b>${esc(d.drag.label)}</b> has the most room to rise (${n1(d.drag.missing)} points to its maximum).`}
        ${nx.next?`<b>${esc(nx.next.rating)}</b> starts at ${n1(nx.next.at)}, which is <b>${n1(nx.next.gap)}</b> more.`:'It already has the top rating.'}${nx.floor?` It drops below ${esc(nx.floor.rating)} if it loses more than ${n1(nx.floor.cushion)}.`:''}</p>
        ${nx.next?(route.length?`<div class="scr"><span class="mutc">Any one of these alone would get it there:</span>${route.map(r=>`<div><b>${esc(r.label)}</b> ${n1(r.from)} → ${n1(r.to)}${r.means?`, ${esc(r.means)}`:''}</div>`).join('')}</div>`:'<p>No single available component could reach the next threshold on its own.</p>'):''}
        ${gateTxt}</div></div>`;
    waterfall(b.querySelector('.wf'), d);
  }

  function waterfall(b, d){
    const c=d.change;
    if(!c){ b.innerHTML=`<p style="margin-top:0">No earlier scan of this ticker to compare with yet.</p>`; return; }
    const steps=c.steps.filter(s=>s.delta).sort((x,y)=>Math.abs(y.delta)-Math.abs(x.delta));
    let run=c.from; const seq=steps.map(s=>{ const a=run; run+=s.delta; return {...s,a,b:run}; });
    const lo=Math.min(c.from,c.to,...seq.map(s=>s.b))-1.5, hi=Math.max(c.from,c.to,...seq.map(s=>s.b))+1.5, X=v=>(v-lo)/(hi-lo)*100;
    const bar=(l,a,z,col,v,t)=>`<div class="${t||''}"><span>${l}</span><span class="t"><i style="left:${Math.min(X(a),X(z))}%;width:${a===z?'4px':Math.abs(X(z)-X(a))+'%'};background:${col}"></i></span><span class="r">${v}</span></div>`;
    const fmt=(k,v)=>k==='price'?money(v):k==='mentions'?big(v):sgn(v);
    b.innerHTML=`<div class="scw">${bar('Last scan'+(c.prev_at?` <span class="mutc">${ago(c.prev_at)}</span>`:''),c.from,c.from,'var(--mut)',n1(c.from),'tot')}${seq.map(s=>bar(esc(s.label),s.a,s.b,s.delta>0?'var(--gain)':'var(--loss)',`<span class="${cls(s.delta)}">${s1(s.delta)}</span>`)).join('')}${bar('Now',c.to,c.to,'var(--cyan)',n1(c.to),'tot')}</div>
      ${seq.length?'':'<p>No component moved enough to change the score.</p>'}
      ${c.drivers.length?`<p>${c.drivers.map(x=>`${esc(x.label)} ${fmt(x.key,x.from)} → <b>${fmt(x.key,x.to)}</b>`).join(' · ')}</p>`:''}${c.reweighted?'<p>The scoring weights changed between these scans. That effect is shown separately.</p>':''}`;
  }

  function ifTab(b, d){
    const vals=Object.fromEntries(d.parts.map(p=>[p.key,p.value])), w=Object.fromEntries(d.parts.map(p=>[p.key,p.weight/100])), base={...vals};
    const slack=d.score-d.parts.reduce((s,p)=>s+p.value*p.weight/100,0);
    const score=()=>Math.max(0,Math.min(100,d.parts.reduce((s,p)=>s+vals[p.key]*w[p.key],0)+slack));
    const rate=s=>{ let r='Avoid'; for(const [n,t] of d.thresholds) if(+s.toFixed(1)>=t) r=n; return r; };
    const say=(k,v)=>{ const i=d.inputs; if(k==='mention_volume') return i.max_mentions?`~${big(Math.expm1(v/100*Math.log1p(i.max_mentions)))} mentions`:''; if(k==='mention_velocity') return v>=100?'4x or more':v<=0?'¼x or less':(2**((v/100-.5)*4)).toFixed(1)+'x vs matched sources a day ago'; return (v/50-1>=0?'+':'')+(v/50-1).toFixed(2); };
    b.innerHTML=`<div class="scwi-s"><span class="big num"></span><span class="rt"></span><span class="mutc df"></span><span class="spacer"></span><button class="sm" data-r>Reset</button></div>
      <div class="scwi">${d.parts.map(p=>`<div><span>${T(COMP_TERM[p.key],esc(p.label))}</span><input type="range" min="0" max="100" step="1" value="${p.value}" data-k="${p.key}" aria-label="${esc(p.label)}" style="accent-color:${COMP_COL[p.key]}"><span class="r v"></span><span class="r p"></span><span class="mutc u" style="font-size:12px"></span></div>`).join('')}</div>
      <p>Each 10 points of a component is worth ${d.parts.map(p=>`${esc(p.label.toLowerCase())} ${(p.weight/10).toFixed(1)}`).join(', ')}. ${T('what_if','This is arithmetic')}, not a forecast. Real changes come together: more mentions lift volume and velocity at once.</p>`;
    const draw=()=>{ const s=score(), r=rate(s), blocked=['capped','would_cap'].includes(d.gate.state)&&/Buy/.test(r);
      b.querySelector('.big').textContent=s.toFixed(1); b.querySelector('.rt').innerHTML=`<span class="rating ${ratingClass(blocked?'Watch':r)}">${blocked?'Watch':esc(r)}</span>${blocked?` <span class="amb" style="font-size:12px">${esc(r)} by score, held by the quality gate</span>`:''}`;
      const df=s-d.score; b.querySelector('.df').innerHTML=Math.abs(df)<.05?'as scored':`<span class="${cls(df)}">${s1(df)}</span> from ${n1(d.score)}`;
      b.querySelectorAll('[data-k]').forEach(i=>{ const k=i.dataset.k, row=i.parentElement; row.querySelector('.v').textContent=Math.round(vals[k]); row.querySelector('.p').innerHTML=`${(vals[k]*w[k]).toFixed(1)} pts`; row.querySelector('.u').textContent=say(k,vals[k]); }); };
    b.oninput=e=>{ const k=e.target.dataset?.k; if(k){ vals[k]=+e.target.value; draw(); } };
    b.querySelector('[data-r]').onclick=()=>{ Object.assign(vals,base); b.querySelectorAll('[data-k]').forEach(i=>i.value=base[i.dataset.k]); draw(); };
    draw();
  }

  async function simTab(b, d0, tk, alive){
    b.innerHTML=loaders; let d; try{ d=await rawApi('/api/screen/similar/'+encodeURIComponent(tk)); }catch(e){ if(alive()) b.innerHTML=`<p>Couldn't look up past setups: ${esc(e.message)}</p>`; return; }
    if(!alive()) return;
    if(!d.ok){ b.innerHTML=`<p style="margin-top:0">${esc(d.reason)}</p>`; return; }
    let h=d.horizons.find(x=>x.days===10&&x.enough)?10:(d.horizons.find(x=>x.enough)||d.horizons[0]).days;
    const draw=()=>{ const H=d.horizons.find(x=>x.days===h), xs=d.examples.map(e=>e['x'+h]).filter(v=>v!=null);
      b.innerHTML=`<p style="margin-top:0">The ${d.n} closest of ${d.pool} past ${T('similar_setups','setups')} with a component profile like today's, and what the price did next.${d.demo?' <span class="amb">Made-up demo history.</span>':''}</p>
        <div class="scx-2"><div><table><thead><tr><th>After</th><th>Cases</th><th>Median return</th><th>vs SPY, mean</th><th>Likely range</th><th>Beat SPY</th></tr></thead><tbody>${d.horizons.map(x=>`<tr class="click" data-h="${x.days}" style="${x.days===h?'background:var(--s2)':''}"><td>${x.days} days</td><td class="num">${x.n_spy} <span class="mutc">in ${plural(x.weeks,'week')}</span></td>${x.enough?`<td class="num ${cls(x.ret.median)}">${signed(x.ret.median)}</td><td class="num ${cls(x.excess.mean)}">${signed(x.excess.mean)}</td><td class="num mutc">${x.ci?`${signed(x.ci[0])} to ${signed(x.ci[1])}`:'too few weeks'}</td><td class="num">${x.excess.up}%</td>`:`<td colspan="4" class="mutc">Not enough yet, needs ${d.min_n}</td>`}</tr>`).join('')}</tbody></table>
          ${H.enough?`<p>${H.ci&&H.ci[0]<=0&&H.ci[1]>=0?`The likely range at ${h} days includes zero, so this is not clearly different from just holding SPY.`:H.ci?`At ${h} days the range stays on one side of zero, but see the caveats.`:''} Half of the cases landed between ${signed(H.excess.p25)} and ${signed(H.excess.p75)} against SPY. Worst ${signed(H.excess.worst)}.</p>`:''}
          <p>Caveats: holding periods overlap and the same names repeat (${plural(H.tickers,'ticker')}), so there is less independent evidence than the count suggests. Trading costs are not included. A past average is not a prediction.</p></div>
        <div><h5>${h}-day return minus SPY, case by case</h5><div class="ch"></div>
          <details style="margin-top:10px;font-size:12.5px"><summary style="cursor:pointer">Closest matches</summary><div style="max-height:260px;overflow:auto"><table><thead><tr><th>Ticker</th><th>When</th><th>Score</th><th title="Weighted average gap between the two profiles, in points of 100">Gap</th><th>${h}d</th><th>vs SPY</th></tr></thead><tbody>${d.examples.map(e=>`<tr><td><b>${esc(e.ticker)}</b></td><td class="mutc">${esc(fmtDay(e.at.slice(0,10)))} ${esc(e.at.slice(0,4))}</td><td class="num">${n1(e.score)}</td><td class="num mutc">${n1(e.distance)}</td><td class="num ${cls(e['r'+h])}">${e['r'+h]==null?'pending':signed(e['r'+h])}</td><td class="num ${cls(e['x'+h])}">${signed(e['x'+h])}</td></tr>`).join('')}</tbody></table></div></details></div></div>`;
      b.querySelectorAll('[data-h]').forEach(r=>r.onclick=()=>{ h=+r.dataset.h; draw(); });
      hist(b.querySelector('.ch'), xs); };
    draw();
  }
  function hist(box, xs){
    if(xs.length<5){ box.innerHTML=`<p>${plural(xs.length,'case')} so far, too few to draw.</p>`; return; }
    const m=Math.max(...xs.map(Math.abs)), step=[1,2,2.5,5,10,20,50].find(s=>m/s<=6)||100, lo=Math.floor(Math.min(...xs)/step), hi=Math.floor(Math.max(...xs)/step), items=[];
    for(let i=lo;i<=hi;i++){ const n=xs.filter(x=>Math.floor(x/step)===i).length; items.push({label:s1(i*step), value:n, color:i<0?'var(--loss)':'var(--gain)', tip:`${s1(i*step)}% to ${s1((i+1)*step)}%<br><b>${plural(n,'case')}</b>`}); }
    SFViz.cols(box,{items,height:170,fmt:v=>Number.isInteger(v)?String(v):'',xLabel:'% ahead of SPY (left edge of each bar)'});
  }

  const buzzData = () => api('/api/screen/buzz');
  async function chatTab(b, d0, tk, alive){
    b.innerHTML=loaders; let d; try{ d=await buzzData(); }catch(e){ if(alive()) b.innerHTML=`<p>Couldn't load chatter: ${esc(e.message)}</p>`; return; }
    if(!alive()) return; const it=d.items.find(x=>x.ticker===tk);
    if(!it){ b.innerHTML='<p style="margin-top:0">No mentions in this scan, so there is nothing to break down.</p>'; return; }
    b.innerHTML=`<div class="scx-2"><div><h5>${T('share_of_chatter','Share of chatter')}, last ${it.hist.length} scan days</h5><div class="c1"></div><h5 style="margin-top:12px">Price at each scan</h5><div class="c2"></div></div><div>${talk(it,d)}</div></div>`;
    drawHist(b.querySelector('.c1'), b.querySelector('.c2'), it);
  }
  function drawHist(a, z, it){
    const h=it.hist, none=`Needs scans on at least two different days. There ${h.length===1?'is one':'are '+h.length} so far.`;
    SFViz.line(a,{height:130,series:[{name:'Share of chatter',pts:h.map(x=>[x.day,x.share]),area:true,base:0}],yMin:0,fmtY:v=>n1(v)+'%',empty:none});
    SFViz.line(z,{height:110,series:[{name:'Price',pts:h.map(x=>[x.day,x.price]),color:SFViz.PAL[2]}],fmtY:v=>'$'+n1(v),empty:none});
  }
  const PCOL={serious:'#1FA3CC',degen:'#E255B4',stocktwits:'#9B6BFF',x:'#CFC8EE',tiktok:'#FF6B7E',youtube:'#D9532F',news:'#17A673',ape:'#D98A1F'};
  const mixBar=(m,w='')=>`<span class="mixb" ${w} role="img" aria-label="${esc(m.parts.map(p=>`${p.label} ${p.pct}%`).join(', '))}" title="${esc(m.parts.map(p=>`${p.label}: ${p.n} (${p.pct}%)`).join('\n'))}">${m.parts.map(p=>`<i style="width:${p.pct}%;background:${PCOL[p.key]}"></i>`).join('')}</span>`;
  const KIND={loud_flat:['Louder, price flat','Talk is well above normal but the price hasn\'t moved much. Early interest or empty noise; the numbers can\'t say which.'],
    loud_up:['Louder, price up','Attention is chasing a move that already happened. Late buyers are more likely here.'], loud_down:['Louder, price down','People are arguing about a falling price. Bad news or bagholding.'],
    quiet_up:['Quieter, price up','The price is rising while talk fades. The crowd isn\'t what\'s pushing it.'], quiet_down:['Quieter, price down','Falling out of favour on both counts.'],
    fading:['Fading, price flat','The crowd is moving on and the price isn\'t reacting.'], loud:['Louder','More talk than usual. No price history to compare with.'], steady:['Normal levels','Chatter is close to its recent average.']};
  function talk(it, d){
    const v=it.div, c=it.conc, x=it.disp;
    return `<h5>Compared with its own normal</h5><p style="margin-top:0">${v?`<b>${KIND[v.kind][0]}.</b> ${KIND[v.kind][1]} Share of chatter is ${n1(v.share_now)}% over the last 3 scan days against ${n1(v.share_base)}% before (${n1(v.ratio)}x)${v.price_pct!=null?`, with the price ${signed(v.price_pct)}`:''}.`:`Needs ${d.need_days} scan days of history. It has ${it.hist.length}.`}</p>
      <h5>Where the ${plural(it.mentions,'mention')} come from</h5>${mixBar(it.mix)}<p>${it.mix.parts.map(p=>`<span style="white-space:nowrap"><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${PCOL[p.key]};margin-right:5px"></i>${esc(p.label)} <b>${p.n}</b></span>`).join(' &nbsp; ')}</p>
      <p>${concText(c)}</p><h5>Do they agree?</h5><p style="margin-top:0">${dispText(x)}</p>`;
  }
  const concText=c=>c.basis==='all'?`Every Reddit mention comes from <b>r/${esc(c.top)}</b> (${c.n}).${c.one_source?' One community is driving this.':''}`
    :c.basis==='sample'?`Seen in ${plural(c.subs,'subreddit')}. <b>r/${esc(c.top)}</b> has ${c.top_pct}% of the ${c.n} sample posts kept.${c.one_source?' One community is driving most of this.':''}`
    :c.subs?`Seen in ${plural(c.subs,'subreddit')}. Too few sample posts to say which one leads.`:'No subreddit detail for this ticker.';
  const dispText=x=>`${x.sd!=null?`<b>${x.label}.</b> Of ${x.n} sample posts, ${x.bull} read bullish and ${x.bear} bearish (${T('sentiment_dispersion','spread')} ${x.sd}).`:`Only ${plural(x.n,'sample post')} with text, too few to judge.`}${x.tags?` StockTwits tags: ${x.tag_bull_pct}% bullish of ${x.tags}.`:''}`;

  SF.drawer.push(async (tk, d, body)=>{
    const slot=body&&body.querySelector('#dmExplain'); if(!slot || !d.signal) return;
    const box=document.createElement('div'); slot.innerHTML=`<h4 style="margin-top:0">${T('signal_score','Why this score')}</h4>`; slot.appendChild(box);
    const ok=await mountExplain(box, tk, true);
    if(STATE.drawerTk!==tk) return;
    if(!ok){ slot.innerHTML=''; return; }                       // the plain bars below stay as the fallback
    body.querySelector('.dsec[data-title="Signal"]')?.remove();   // the full version replaces them
  });

  // =============================================================== buzz ====
  (SF.after.buzz = SF.after.buzz || []).push(async view=>{
    if(!view || view.querySelector('#bzLab')) return;
    view.insertAdjacentHTML('afterbegin',`<div class="panel" id="bzLab" style="margin-bottom:14px"><div class="panel-h"><h2>${ic('buzz',15)}Chatter against price</h2><span class="sub" id="bzSub"></span><span class="spacer"></span><span class="segs sm" id="bzSeg"></span></div><div id="bzBody"><div class="note">${loaders}</div></div></div>`);
    let d; try{ d=await buzzData(); }catch(e){ if(el('bzBody')) el('bzBody').innerHTML=`<div class="note">Couldn't load the chatter history: ${esc(e.message)}</div>`; return; }
    if(!el('bzBody')) return;
    if(!d.items.length){ el('bzBody').innerHTML='<div class="note">Nothing was mentioned in the last scan. Run one to fill this in.</div>'; return; }
    el('bzSub').innerHTML=d.demo?demoTag('made-up demo history'):`${plural(d.days,'scan day')} of history`;
    const tabs=[['map','Divergence'],['hist','History'],['mix','Where it comes from']]; let cur=store.get('bzTab','map'), pickTk=d.items[0].ticker; if(!tabs.some(t=>t[0]===cur)) cur='map';
    const draw=()=>{ const seg=el('bzSeg'), b=el('bzBody'); if(!b) return;
      seg.innerHTML=tabs.map(([k,l])=>`<button class="seg ${k===cur?'on':''}" data-t="${k}">${l}</button>`).join('');
      ({map:bzMap,hist:bzHist,mix:bzMix})[cur](b,d,()=>pickTk,t=>{ pickTk=t; draw(); }); };
    el('bzSeg').onclick=e=>{ const t=e.target.closest('[data-t]'); if(t){ cur=t.dataset.t; store.set('bzTab',cur); draw(); } };
    draw();
  });
  function bzMap(b, d){
    const it=d.items.filter(x=>x.div&&x.div.price_z!=null);
    if(!it.length){ b.innerHTML=`<div class="note">${T('buzz_divergence','Divergence')} compares the last 3 scan days with the ones before, so it needs scans on ${d.need_days} different days. You have ${d.days}.</div>`; return; }
    const kinds=['loud_flat','loud_up','loud_down','quiet_up','quiet_down','fading','steady'].map(k=>[k,it.filter(x=>x.div.kind===k).sort((p,q)=>Math.abs(q.div.log2)-Math.abs(p.div.log2))]).filter(x=>x[1].length);
    b.innerHTML=`<div class="bzg"><div><div class="ch"></div><p class="mutc" style="font-size:12px;margin:8px 0 0">Up means louder than its own normal. Across is the price move over the same days, measured in that stock's usual moves, so ±1 is an ordinary wiggle. ${T('buzz_divergence','How to read this')}</p></div>
      <div>${kinds.map(([k,l])=>`<div class="bzk"><h5>${KIND[k][0]}</h5>${k==='steady'?'':`<p>${KIND[k][1]}</p>`}${l.slice(0,10).map(x=>`<span class="chip" data-tk="${esc(x.ticker)}"><b>${esc(x.ticker)}</b> ${n1(x.div.ratio)}x · ${signed(x.div.price_pct)}</span>`).join('')}</div>`).join('')}</div></div>`;
    b.querySelectorAll('[data-tk]').forEach(c=>c.onclick=()=>openTicker(c.dataset.tk));
    const col=k=>({loud_flat:'#D98A1F',loud_up:'#17A673',loud_down:'#E255B4',quiet_up:'#1FA3CC'})[k]||'#A39BC9';
    SFViz.scatter(b.querySelector('.ch'),{height:390,xLabel:'Price move, in usual moves',yLabel:'Chatter vs its normal',x0:0,y0:0,fmtY:v=>n1(2**v)+'x',fmtX:v=>s1(v),quads:['Louder, price down','Louder, price up','Quieter, price down','Quieter, price up'],
      points:it.map(x=>({x:x.div.price_z,y:x.div.log2,label:x.ticker,color:col(x.div.kind),r:Math.min(11,4+Math.sqrt(x.div.share_now)*1.3),onclick:()=>openTicker(x.ticker),
        tip:`<b>${esc(x.ticker)}</b> ${KIND[x.div.kind][0]}<div>Share of chatter ${n1(x.div.share_base)}% → <b>${n1(x.div.share_now)}%</b></div><div>Price <b>${signed(x.div.price_pct)}</b></div>`}))});
  }
  function bzHist(b, d, get, set){
    const it=d.items.slice(0,14), cur=d.items.find(x=>x.ticker===get())||it[0], days=[...new Set(it.flatMap(x=>x.hist.map(h=>h.day)))].sort().slice(-16);
    if(days.length<2){ b.innerHTML=`<div class="note">History builds up one scan day at a time. You have ${plural(days.length,'day')}, and it takes two to draw a line.</div>`; return; }
    const val=it.map(x=>{ const by=Object.fromEntries(x.hist.map(h=>[h.day,h])), av=x.hist.reduce((s,h)=>s+h.share,0)/(x.hist.length||1); return days.map(y=>by[y]?Math.log2((by[y].share+.05)/(av+.05)):null); });
    b.innerHTML=`<div class="bzg"><div><div class="hm"></div><p class="mutc" style="font-size:12px;margin:8px 0 0">Each row is compared with that ticker's own average ${T('share_of_chatter','share of chatter')}. Green is louder than usual, red is quieter. Click a row to chart it.</p></div>
      <div><h5 style="margin:0 0 8px;font-size:14px">${esc(cur.ticker)} <span class="mutc" style="font-weight:400;font-size:12px">share of all mentions in each scan</span></h5><div class="c1"></div><div class="mutc" style="font-size:12px;margin:8px 0 4px">Price at each scan</div><div class="c2"></div></div></div>`;
    SFViz.heat(b.querySelector('.hm'),{rows:it.map(x=>x.ticker),cols:days.map(y=>+y.slice(5,7)+'/'+ +y.slice(8)),values:val,max:2,fmt:v=>n1(2**v)+'x',tip:(r,c,v)=>{ const h=it[r].hist.find(z=>z.day===days[c]); return `<b>${esc(it[r].ticker)}</b> ${esc(fmtDay(days[c]))}<div>${plural(h.mentions,'mention')}, ${n1(h.share)}% of chatter</div><div>${n1(2**v)}x its average</div>`; }});
    b.querySelectorAll('.hm tbody tr').forEach((tr,i)=>{ tr.style.cursor='pointer'; if(it[i].ticker===cur.ticker) tr.querySelector('th').style.color='var(--cyan)'; tr.onclick=()=>set(it[i].ticker); });
    drawHist(b.querySelector('.c1'), b.querySelector('.c2'), cur);
  }
  function bzMix(b, d){
    const tot=d.platforms.reduce((s,p)=>s+p.n,0)||1;
    b.innerHTML=`<div style="padding:12px 18px;display:flex;gap:6px 18px;flex-wrap:wrap;font-size:12.5px;border-bottom:1px solid var(--line)">${d.platforms.map(p=>`<span><i style="display:inline-block;width:9px;height:9px;border-radius:2px;background:${PCOL[p.key]};margin-right:6px"></i>${esc(p.label)} <b>${p.n}</b> <span class="mutc">${Math.round(p.n/tot*100)}%</span></span>`).join('')}</div>
      <div class="scroll" style="max-height:460px"><table><thead><tr><th>Ticker</th><th>Mentions</th><th style="width:26%">Platform mix</th><th>${T('source_concentration','Effective platforms')}</th><th>${T('source_concentration','Loudest subreddit')}</th><th>${T('sentiment_dispersion','Agreement')}</th><th>Bullish / bearish posts</th><th>StockTwits tags</th></tr></thead><tbody>
      ${d.items.map(x=>{ const c=x.conc, s=x.disp; return `<tr class="click" data-tk="${esc(x.ticker)}"><td><span class="tk">${esc(x.ticker)}</span>${c.one_source?'<span class="bdg" style="background:var(--warn-t);color:var(--warn)" title="Most of this talk comes from one community">one source</span>':''}</td><td class="num">${x.mentions}</td><td>${mixBar(x.mix)}</td><td class="num">${n1(x.mix.effective)}</td>
        <td>${c.top?`r/${esc(c.top)} <span class="num ${c.top_pct>=70?'amb':'mutc'}">${c.top_pct}%${c.basis==='sample'?` of ${c.n} sampled`:''}</span>`:`<span class="mutc">${c.subs?plural(c.subs,'sub')+', too few samples':'—'}</span>`}</td>
        <td>${s.label?`${s.label} <span class="mutc num">±${s.sd}</span>`:`<span class="mutc">${plural(s.n,'post')}, too few</span>`}</td><td class="num">${s.sd!=null?`<span class="pos">${s.bull}</span> / <span class="neg">${s.bear}</span> <span class="mutc">of ${s.n}</span>`:'<span class="mutc">—</span>'}</td><td class="num">${s.tags?`${s.tag_bull_pct}% <span class="mutc">of ${s.tags}</span>`:'<span class="mutc">—</span>'}</td></tr>`; }).join('')}</tbody></table></div>
      <div class="footnote">Subreddit shares and agreement are estimated from the handful of sample posts kept per ticker, so treat them as a hint.</div>`;
    b.querySelectorAll('tr[data-tk]').forEach(r=>r.onclick=()=>openTicker(r.dataset.tk));
  }

  // ============================================================== degen ====
  const dg={size:Math.max(1,+store.get('dgSize',1000)||1000), th:store.get('dgTh','30'), sort:store.get('dgSort','mentions'), d:null, for:null};
  const D_SORT={mentions:['Most mentioned',r=>r.mentions], risk:['Highest risk',r=>r.risk_score], short:['Most shorted',r=>r.short_pct_float], rot:['Float turning over fastest',r=>dg.d?.items[r.ticker]?.liquidity?.rotation_last], liq:['Hardest to sell',r=>{ const v=dg.d?.items[r.ticker]?.liquidity?.dollar_vol; return v==null?null:-v; }]};
  if(!D_SORT[dg.sort]) dg.sort='mentions'; if(!['30','20','10'].includes(dg.th)) dg.th='30';
  const PART_COL=['#FF4D78','#FF8A1F','#FFB338','#E255B4','#9B6BFF','#1FA3CC','#17A673','#A39BC9'];

  S.renderDegen = () => {
    if(!STATE.degen.length){ STATE.ctx=[]; V().innerHTML=`<div class="panel">${STATE.recs.length?'<div class="note">No degen plays in the last scan. Nothing met two or more of the high-risk conditions.</div>':emptyScan()}</div>${disclaimer()}`; return; }
    if(dg.for!==STATE.degen){ dg.for=STATE.degen; const mine=dg.for; dg.d=null; dg.err=null;
      rawApi('/api/screen/degen').then(d=>{ if(dg.for!==mine) return; dg.d=d; if(STATE.view==='degen') S.renderDegen(); }).catch(e=>{ if(dg.for!==mine) return; dg.err=e.message; if(STATE.view==='degen') S.renderDegen(); }); }
    const f=D_SORT[dg.sort][1], list=[...STATE.degen].sort((a,b)=>{ const x=f(a), y=f(b); return x==null||y==null?(x==null)-(y==null):y-x; });
    STATE.ctx=list.map(r=>r.ticker);
    V().innerHTML=`<div class="panel" style="margin-bottom:14px"><div class="panel-h"><h2>${ic('flame',15)}What happened after past spikes</h2><span class="sub">in the names below</span>${dg.d?.demo?demoTag('demo prices'):''}<span class="spacer"></span>
        <span class="segs sm" id="dgTh">${['30','20','10'].map(t=>`<button class="seg ${t===dg.th?'on':''}" data-t="${t}">+${t}% or more</button>`).join('')}</span></div><div id="dgPool"></div>
      <div class="dghead" style="border-top:1px solid var(--line)"><label>If you held $ <input id="dgSize" type="number" min="1" step="100" value="${dg.size}" aria-label="Position size in dollars"></label><span>shows how much of a normal day's trading you would be when you sell.</span><span class="spacer"></span>
        <label>Sort <select id="dgSort">${Object.entries(D_SORT).map(([k,v])=>`<option value="${k}" ${k===dg.sort?'selected':''}>${v[0]}</option>`).join('')}</select></label></div></div>
      <div class="cards degen">${list.map(card).join('')}</div>${disclaimer()}`;
    pool2();
    el('dgTh').onclick=e=>{ const t=e.target.closest('[data-t]'); if(t){ dg.th=t.dataset.t; store.set('dgTh',dg.th); S.renderDegen(); } };
    el('dgSort').onchange=e=>{ dg.sort=e.target.value; store.set('dgSort',dg.sort); S.renderDegen(); };
    el('dgSize').oninput=e=>{ const v=+e.target.value; if(!(v>0)) return; dg.size=v; store.set('dgSize',v); list.forEach(r=>{ const x=document.querySelector(`[data-exit="${CSS.escape(r.ticker)}"]`); if(x) x.innerHTML=exitCell(dg.d?.items[r.ticker]?.liquidity); }); };
  };
  function pool2(){
    const b=el('dgPool'), d=dg.d; if(!b) return;
    if(!d){ b.innerHTML=`<div class="note">${dg.err?`Couldn't load price history: ${esc(dg.err)}`:loaders}</div>`; return; }
    const p=d.pooled[dg.th];
    if(!d.names){ b.innerHTML='<div class="note" style="padding:14px">No price history came back for these names, so past spikes can\'t be counted.</div>'; return; }
    if(!p.n){ b.innerHTML=`<div class="note" style="padding:14px">No jump of ${dg.th}% within three sessions in two years of prices for ${plural(d.names,'name')}. Try a smaller spike size.</div>`; return; }
    if(p.d5.n<d.min_events){ b.innerHTML=`<div class="note" style="padding:14px">Only ${plural(p.n,'spike')} of ${dg.th}% or more in two years across ${plural(d.names,'name')}. That's under the ${d.min_events} needed to say anything, so each card shows its own cases instead.</div>`; return; }
    const cell=(l,v,s,c='')=>`<div class="mbox"><div class="l">${l}</div><div class="n ${c}">${v}</div><div class="mutc" style="font-size:11.5px">${s}</div></div>`;
    b.innerHTML=`<div class="dgstats" style="padding-top:12px">${[['1','Next day'],['5','A week later'],['20','A month later']].map(([k,l])=>{ const x=p['d'+k]; return cell(l,signed(x.median),x.n?`median of ${x.n}, ${x.down}% were lower`:'no finished cases',cls(x.median)); }).join('')}
      ${cell('Lowest close within a month',signed(p.max_down),`median of ${p.done}`,'neg')}${cell(T('spike_fade','Gave it all back'),p.round_trip==null?'—':p.round_trip+'%',`of ${p.done} fell back to where the spike began`)}</div>
      <div class="footnote">${plural(p.n,'spike')} of ${dg.th}% or more within three sessions, two years, ${plural(d.names,'name')}. These names are on the page because they're hot today, and ones that were delisted are missing, so real spikes ended worse than this on average.${d.skipped?` ${d.skipped} less-mentioned names were skipped.`:''}</div>`;
  }
  function exitCell(l){
    if(!l||!l.dollar_vol) return '<div class="l">Exit</div><div class="v">—</div><div class="x">no volume history</div>';
    const p=dg.size/l.dollar_vol*100, days=dg.size/(l.dollar_vol*.05), c=p>5?'neg':p>1?'amb':'';
    return `<div class="l">${T('exit_liquidity','Your')} $${big(dg.size)}</div><div class="v ${c}">${p<.01?'<0.01':p<1?p.toFixed(2):p.toFixed(1)}%</div><div class="x">of ${usd(l.dollar_vol)} a day${days>1?`. About ${Math.ceil(days)} days to sell quietly`:''}</div>`;
  }
  function card(r){
    const x=dg.d?.items[r.ticker], a=x?.anatomy, l=x?.liquidity, sp=x?.spikes[dg.th], tk=tkArg(r.ticker);
    const seg=a?[{label:'Starting point',points:a.base,c:'var(--dim)'},...a.parts.map((p,i)=>({...p,c:PART_COL[i%PART_COL.length]}))]:[], sum=seg.reduce((s,p)=>s+p.points,0), den=Math.max(100,sum);
    return `<div class="dcard"><div class="top"><div class="ttl">${tkLink(r.ticker)} <span class="mutc num">${money(r.price)}</span> <span class="${cls(r.day_change_pct)} num" style="font-size:12px">${pct(r.day_change_pct)}</span></div>
        <span class="risk risk-${esc(r.risk_tier)}" data-term="risk_tier">${esc(r.risk_tier)} · ${esc(r.risk_score)}</span></div>
      <div class="warn">${esc((r.position_warning||'').replace(/^\u26a0\s*/,''))}</div>
      <div class="body"><div class="cardspark">${(r.spark||[]).length>1?sparkline(r.spark,260,30,false):''}</div>
        <div class="metrics">
          <div class="metric"><span class="l">${T('mention_volume','Mentions')}</span><span class="n">${r.mentions}${r.velocity_spike?' '+FLAME():''}</span></div>
          <div class="metric"><span class="l">${T('rel_volume','Rel vol')}</span><span class="n">${r.rel_volume?r.rel_volume+'x':'—'}</span></div>
          <div class="metric"><span class="l">${T('short_interest','Short')}</span><span class="n ${r.short_pct_float>=20?'amb':''}">${r.short_pct_float!=null?r.short_pct_float.toFixed(0)+'%':'—'}</span></div>
          <div class="metric"><span class="l">1M</span><span class="n ${cls(r.chg_1mo)}">${pct1(r.chg_1mo)}</span></div>
          <div class="metric"><span class="l">${T('sentiment','Social')}</span><span class="n">${sgnCell(social(r))}</span></div></div>
        ${r.options?.unusual_count?`<div class="flowchip">${ic('zap',12)} ${r.options.unusual_count} unusual option prints · C/P ${r.options.call_put_ratio??'—'}</div>`:''}
        ${a?`<div class="dgx"><div class="hd"><span>${T('risk_anatomy','What the risk score is made of')}</span><span class="num">${sum}${a.clamped?', capped at 100':''}</span></div>
          <div class="scs" style="height:12px">${seg.map(p=>`<i style="width:${p.points/den*100}%;background:${p.c}" title="${esc(p.label+': '+p.points)}"></i>`).join('')}</div>
          <div class="dgp"><div><b>${a.base}</b><span>every play starts here</span></div>${a.parts.map((p,i)=>`<div><b style="color:${PART_COL[i%PART_COL.length]}">+${p.points}</b><span>${esc(p.reason||p.label)}</span></div>`).join('')}</div>
          ${a.unknown.length?`<div class="mutc" style="margin-top:6px">Not checked, no data: ${esc(a.unknown.map(u=>u.label.toLowerCase()).join(', '))}. The real risk may be higher.</div>`:''}</div>
          <div class="dgl"><div><div class="l">${T('float_rotation','Float rotation')}</div><div class="v ${l?.rotation_last>=50?'neg':l?.rotation_last>=20?'amb':''}">${l?.rotation_last!=null?n1(l.rotation_last)+'%':'—'}</div><div class="x">${l?.rotation_avg!=null?`last day, ${n1(l.rotation_avg)}% is usual`:l?'float unknown':'no volume history'}</div></div>
            <div data-exit="${esc(r.ticker)}">${exitCell(l)}</div>
            <div><div class="l">Past +${dg.th}% spikes</div><div class="v">${x.bars?sp.n:'—'}</div><div class="x">${!x.bars?'no price history':!sp.n?'none in 2 years':sp.n<3?sp.last.map(e=>`${esc(e.day.slice(0,7))}: ${e.r20!=null?signed(e.r20)+' in a month':'still running'}`).join('<br>'):`median ${signed(sp.d5.median)} a week later`}</div></div></div>`
          :`<ul class="reasons">${(r.risk_reasons||[]).map(y=>`<li>${esc(y)}</li>`).join('')||'<li>Momentum / meme-driven</li>'}</ul>`}
      </div><div class="foot"><button class="sm" onclick="openTicker(${tk})">Details</button>
        ${STATE.watched.has(r.ticker)?'<span class="mutc" style="font-size:12px">On your watchlist</span>':`<button class="sm" onclick="addWatchQuick(${tk})">${ic('plus',12)} Watch</button>`}
        <span class="spacer"></span><span class="srcs">${srcPills(r.sources)}</span></div></div>`;
  }

  // ============================================================== learn ====
  SF.cmds.push({label:'Screen the signals', icon:'search', hint:'action', run:()=>{ go('signals'); setTimeout(()=>el('scQ')?.focus(),60); }});
  const L=(id,term,cat,short,body,why,watch,where,related)=>({id,term,cat,short,body,why,watch,where,related});
  const sig=['signals','Signals'];
  SF.terms.push(
    L('screener','Stock screener','scoring','A filter written as a sentence, like “score > 60 and rsi < 50”. Only tickers that meet it are listed.',
      'Each condition compares one field with a value. Join them with <b>and</b>, <b>or</b> and <b>not</b>, and use brackets when you mix them. <code>and</code> binds tighter than <code>or</code>: <code>a or b and c</code> means <code>a or (b and c)</code>.',
      'The bar above the Signals table checks every scored ticker, shows how many pass each condition, and can save screens you use often.',
      'A screen describes today. If you keep adjusting conditions until the list looks good, you are fitting to noise.', sig, ['screen_missing','signal_score','overfitting']),
    L('screen_missing','Missing data in a screen','scoring','A row with a missing number never passes a condition on that number, even with “not”.',
      'If a ticker has no short interest figure, both <code>short > 10</code> and <code>not short > 10</code> skip it, because the honest answer is “unknown”. Use <code>short is missing</code> to find those rows.',
      'The screen bar lists which numbers were missing and for how many tickers.', 'Small companies and ETFs often lack fundamentals, so conditions on those fields quietly remove them.', sig, ['screener','data_quality']),
    L('score_points','Score points','scoring','Each component\'s share of the 0 to 100 signal score. The shares add up to the score exactly.',
      'Points = component reading × its weight ÷ all weights. A component reading 80 with a 25% weight adds 20 points. The most it could ever add is 25.',
      'Open any row on Signals, or the drawer, to see the split and which component costs the most.', 'Points show how the score was built, not which component is right.', sig, ['signal_score','weights','neutral_baseline']),
    L('neutral_baseline','Neutral baseline','scoring','A reading of 50 on every component gives a score of 50. “vs neutral” is the distance from that.',
      'For sentiment, momentum and smart money, 50 means zero. For mention velocity it means matched chatter is flat versus a day ago, or there is no usable comparison. For mention volume it is just the midpoint of a log scale, so quiet tickers sit below it by nature.',
      'It turns “news adds 7 points” into “news adds nothing special, 7 is what neutral news gives”.', 'Smart money shows 50 both when signals cancel out and when none were found.', sig, ['score_points','signal_score']),
    L('what_if','What-if sliders','scoring','Move a component and see the score and rating it would give.',
      'The sliders use the same weights and rating thresholds as the scan. The text beside each slider translates the reading into real units, like mentions or a sentiment value.',
      'Useful for telling a rating that hangs by a thread from a solid one.', 'It is arithmetic. It says nothing about whether the change will happen or whether the price would follow.', sig, ['score_points','rating']),
    L('similar_setups','Similar past setups','stats','Past signals whose six component readings looked most like this one, and what the price did after.',
      'The app takes the first signal per ticker per week, keeps those at least 10 trading days old, and measures the gap to today\'s profile, weighting each component as the score does. Up to 28 of the closest, within 15 points, are kept. Returns run from the next price you could have traded at and are compared with SPY over the same days.',
      'It answers “when it looked like this before, what happened?” with real counts.', 'Holding periods overlap and names repeat, so 28 cases may be worth only a handful of independent ones. Under 12 cases no average is shown.', sig, ['forward_return','excess_return','confidence_interval','overfitting']),
    L('share_of_chatter','Share of chatter','social','A ticker\'s mentions divided by all mentions in the same scan.',
      'A deep scan reads far more posts than a quick one, so raw counts jump around for reasons that have nothing to do with the stock. Dividing by the total removes most of that.',
      'The Buzz history and divergence views use it to compare scans fairly.', 'If one meme stock explodes, everyone else\'s share falls even though their own chatter hasn\'t changed.', ['buzz','Social buzz'], ['mention_volume','buzz_divergence']),
    L('buzz_divergence','Buzz and price divergence','social','When chatter and price stop moving together: talk surges but the price is flat, or the price climbs while talk fades.',
      'The last 3 scan days are compared with up to 10 before them. The price move is divided by that stock\'s usual move over the same time, so “flat” is judged fairly for calm and wild stocks.',
      'It separates names people are just talking about from names that are actually moving.', 'Rising talk with a flat price is not a buy sign. Often nothing follows.', ['buzz','Social buzz'], ['share_of_chatter','volatility','pump']),
    L('source_concentration','Source concentration','social','How much of the talk comes from one place. One subreddit driving everything is a warning sign.',
      '“Effective platforms” is 1 when everything comes from a single platform and rises as talk spreads evenly. The subreddit share is estimated from the few sample posts kept per ticker, unless only one subreddit was seen.',
      'Interest that shows up independently in several places is harder to fake.', 'Small samples: 5 of 6 posts from one sub is a hint, not proof.', ['buzz','Social buzz'], ['pump','crowded']),
    L('sentiment_dispersion','Sentiment spread','social','How much posts disagree. A neutral average can hide a fierce argument.',
      'Each sample post is scored from −1 to +1 and the spread is their standard deviation. Under 0.3 is called one-sided, 0.5 or more is split.',
      'Two tickers can both average 0.1: one because nobody cares, one because half love it and half hate it.', 'Based on up to 8 post titles, and the scorer misses sarcasm.', ['buzz','Social buzz'], ['sentiment','vader','bull_bear']),
    L('risk_anatomy','Risk score breakdown','risk','Which facts add how many points to a degen play\'s risk score.',
      'Every play starts at 30. Fixed points are added for things like a sub-$1 price, a tiny company, a low float, heavy shorting or a recent dilution filing, up to 100.',
      'Two plays with the same score can be risky for different reasons. The breakdown shows which.', 'Missing data adds nothing, so an obscure ticker can look safer than it is.', ['degen','Degen plays'], ['risk_tier','dilution','float']),
    L('float_rotation','Float rotation','short','Shares traded in a day divided by all shares available to trade. 100% means the whole float changed hands.',
      'Float rotation = volume ÷ float. Big companies turn over well under 2% a day. In a mania it can pass 100%, which means the same shares are being flipped by day traders again and again.',
      'High rotation says today\'s holders are mostly short-term and will leave quickly.', 'Float figures can be months old. After a reverse split or a new share sale the number can be badly wrong.', ['degen','Degen plays'], ['float','rel_volume','squeeze']),
    L('exit_liquidity','Exit liquidity','risk','How easily you could sell. It compares your position with the dollars that trade on a normal day.',
      'The daily figure is the median of price × volume over 20 sessions. Traders often try to stay under about 5% of a day\'s volume so their own selling doesn\'t push the price down.',
      'Being right about a stock doesn\'t help if you can\'t get out. Early buyers in a pump sell to late ones, who become the exit liquidity.', 'Volume dries up exactly when everyone wants out, so the real exit is usually worse than the median suggests.', ['degen','Degen plays'], ['dollar_volume','slippage','bid_ask_spread']),
    L('spike_fade','Spike and fade','risk','What prices did after a sudden jump, and how often they gave the whole move back.',
      'A spike is a close at least 30% (or 20%, 10%) above one of the previous three closes. After one is counted, the next 20 sessions are skipped so a single mania isn\'t counted five times.',
      'It puts a number on what tends to follow the chart everyone is excited about.', 'Only names that are hot today are included, and delisted ones are gone, so the past looks better than it was.', ['degen','Degen plays'], ['survivorship_bias','pump','backtest']),
    L('rsi','RSI (relative strength index)','macro','A 0 to 100 gauge of how one-sided the last 14 days were. Above 70 is stretched up, below 30 stretched down.',
      'RSI compares the average size of up days with that of down days. 50 means they balance.', 'Use it in a screen, as a column, or on the map.', 'Strong trends can stay above 70 for weeks. A high RSI alone is not a reason to sell.', sig, ['momentum','trend_votes']),
    L('trend_votes','Trend label','macro','Uptrend, mixed or downtrend, from three yes/no checks on moving averages.',
      'Is the price above its 50-day average? Above its 200-day average? Is the 50-day average rising? All yes is an uptrend, all no is a downtrend, anything else is mixed.', 'A quick way to separate dips in rising stocks from falling ones.', 'Moving averages lag, so the label turns after the price does.', sig, ['rsi','momentum']));
  Object.assign(S, {mountExplain, state:st, setQuery});
})();
