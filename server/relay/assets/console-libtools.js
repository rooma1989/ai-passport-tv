/* RooTV Console LibTools Bundle (lazy-loaded)
 * 包含：
 * - 网盘追更规则界面与交互（#/lib/pansou）
 * - 观影统计看板与 Canvas 长图报告导出（#/lib/stats）
 * - 智能规则合集 / 系列电影合集界面与交互（#/lib/local?view=collections）
 * - 离线缓存中心界面与交互（#/lib/local?view=cache）
 * - 私密片库保险箱界面、弹窗与交互（#/lib/vault）
 */
(() => {
  "use strict";
  if (window.__rootvLibTools && window.__rootvLibTools.__ready) return;

  // ---- 网盘追更规则 UI（#8，集成在 #/lib/pansou）----
  const WR_PLATS = [["", "全部平台"], ["quark", "夸克"], ["baidu", "百度"], ["aliyun", "阿里"], ["uc", "UC"], ["115", "115"]];
  const WR_QUALS = [["", "不限画质"], ["4K", "4K"], ["1080P", "1080P"]];
  const WR_INTERVALS = [6, 12, 24, 48];

  function wrModeSwitchHTML() {
    const badge = wrState.totalNew > 0 ? `<em class="wr-badge">${wrState.totalNew}</em>` : "";
    return `<div class="wr-switch" role="group" aria-label="网盘找片模式">
      <button type="button" data-wr-mode="search" aria-pressed="${wrState.mode === "search"}">资源找片</button>
      <button type="button" data-wr-mode="rules" aria-pressed="${wrState.mode === "rules"}">追更规则${badge}</button>
    </div>`;
  }

  function renderWatchRulesHTML() {
    wrHitMap.clear();
    const bar = `<div class="wr-bar">
      <div><h3>自动追更规则</h3><p class="hint">定期巡检盘搜新资源，命中后红点提醒并一键扫码转存</p></div>
      <div class="wr-bar-acts">
        <button type="button" class="btn sm${wrState.formOpen ? "" : " pri"}" id="wrFormToggle">${wrState.formOpen ? "收起表单" : "+ 新建追更规则"}</button>
        <button type="button" class="btn sm" id="wrRunAll"${wrState.runningAll ? " disabled" : ""}>${wrState.runningAll ? "巡检中…" : "立即巡检全部"}</button>
      </div>
    </div>`;
    const form = wrState.formOpen ? `<form class="wr-form" id="wrCreateForm" autocomplete="off">
      <div class="wr-form-grid">
        <label><span>名称</span><input class="field" name="name" maxlength="60" placeholder="例如：庆余年2 4K" required></label>
        <label><span>搜索关键词</span><input class="field" name="query" maxlength="80" placeholder="例如：庆余年2" required></label>
        <label><span>平台</span><select class="field" name="platform">${WR_PLATS.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}</select></label>
        <label><span>画质偏好</span><select class="field" name="quality">${WR_QUALS.map(([v, t]) => `<option value="${v}">${t}</option>`).join("")}</select></label>
        <label><span>巡检周期</span><select class="field" name="interval_hours">${WR_INTERVALS.map((h) => `<option value="${h}"${h === 24 ? " selected" : ""}>每 ${h} 小时</option>`).join("")}</select></label>
      </div>
      <div class="wr-form-acts"><button type="submit" class="btn sm pri"${wrState.saving ? " disabled" : ""}>${wrState.saving ? "创建中…" : "创建规则"}</button><button type="button" class="ghost sm" id="wrFormCancel">取消</button></div>
    </form>` : "";
    let body = "";
    if (wrState.busy && !wrState.rules.length) {
      body = `<p class="hint">正在加载追更规则…</p>`;
    } else if (wrState.error && !wrState.rules.length) {
      body = `<div class="fav-empty"><b>加载失败</b>${esc(wrState.error)}</div>`;
    } else if (!wrState.rules.length) {
      body = `<div class="fav-empty"><b>还没有追更规则</b>点击「+ 新建追更规则」添加关键词，系统会自动帮你盯盘搜新资源。</div>`;
    } else {
      body = `<div class="wr-list">` + wrState.rules.map((r) => {
        const due = watchRuleDueText(r.last_check, r.interval_hours);
        const platLabel = r.platform ? psPlatformLabel(r.platform) : "全部平台";
        const qualPill = r.quality ? `<span class="wr-pill qual">${esc(r.quality)}</span>` : "";
        const unread = Number(r.new_count || 0) > 0 ? `<span class="wr-unread">${Number(r.new_count)} 条新发现</span>` : "";
        const hits = Array.isArray(r.last_hits) ? r.last_hits : [];
        const expanded = wrState.expandedId === r.id;
        const runBusy = wrState.runningId === r.id || wrState.runningAll;
        let hitsHTML = "";
        if (expanded) {
          if (!hits.length) {
            hitsHTML = `<div class="wr-hits"><p class="hint">暂无命中记录，可点击「巡检」立即搜一次。</p></div>`;
          } else {
            hitsHTML = `<div class="wr-hits">` + hits.map((h, idx) => {
              const hKey = `${r.id}:${idx}`;
              wrHitMap.set(hKey, h);
              const hPlat = h.platform || (Array.isArray(h.links) && h.links[0] && h.links[0].platform) || r.platform || "";
              const hTags = Array.isArray(h.tags) ? h.tags.slice(0, 4).map((tg) => `<span class="ps-tag">${esc(tg)}</span>`).join("") : "";
              return `<div class="wr-hit">
                <div class="wr-hit-tx"><b>${esc(h.title || "网盘资源")}</b><div class="wr-hit-meta"><span class="ps-plat ${psPlatCls(hPlat)}">${esc(h.platform_label || psPlatformLabel(hPlat))}</span>${hTags}</div></div>
                <button type="button" class="btn sm pri" data-wr-resolve="${esc(hKey)}">获取资源</button>
              </div>`;
            }).join("") + `</div>`;
          }
        }
        return `<article class="wr-card${r.enabled === false ? " off" : ""}">
          <div class="wr-card-top">
            <div class="wr-card-title"><b>${esc(r.name || r.query)}</b>${unread}</div>
            <button type="button" class="sw" role="switch" aria-checked="${r.enabled !== false}" data-wr-toggle="${esc(r.id)}" aria-label="${r.enabled !== false ? "停用" : "启用"}规则"></button>
          </div>
          <div class="wr-card-meta">
            <span class="wr-pill">词：${esc(r.query)}</span>
            <span class="wr-pill">${esc(platLabel)}</span>
            ${qualPill}
            <span class="wr-due">每 ${Number(r.interval_hours || 24)} 小时 · ${esc(due)}</span>
          </div>
          <div class="wr-card-acts">
            <button type="button" class="btn sm" data-wr-run="${esc(r.id)}"${runBusy ? " disabled" : ""}>${wrState.runningId === r.id ? "巡检中…" : "巡检"}</button>
            <button type="button" class="btn sm${expanded ? " pri" : ""}" data-wr-hits="${esc(r.id)}" aria-expanded="${expanded}">${expanded ? "收起命中" : `查看命中 (${hits.length})`}</button>
            <button type="button" class="ghost sm red" data-wr-del="${esc(r.id)}">删除</button>
          </div>
          ${hitsHTML}
        </article>`;
      }).join("") + `</div>`;
    }
    return bar + form + body;
  }

  async function handleWatchRuleSubmit(form) {
    if (wrState.saving) return;
    const fd = new FormData(form);
    const body = {
      name: String(fd.get("name") || "").trim(),
      query: String(fd.get("query") || "").trim(),
      platform: String(fd.get("platform") || ""),
      quality: String(fd.get("quality") || ""),
      interval_hours: Number(fd.get("interval_hours") || 24),
    };
    if (!body.name || !body.query) { toast("请填写规则名称与搜索关键词", true); return; }
    wrState.saving = true; renderPanSou();
    try {
      const ans = await LT_API.wrCreate(body);
      wrState.saving = false;
      if (ans && ans.ok && ans.rule) {
        wrState.rules.unshift(ans.rule);
        wrState.formOpen = false;
        toast("已创建追更规则「" + body.name + "」");
      } else toast((ans && ans.error) || "创建失败", true);
    } catch (error) {
      wrState.saving = false;
      if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
    }
    renderPanSou();
  }

  async function handleWatchRuleClick(event) {
    const modeBtn = event.target.closest("[data-wr-mode]");
    if (modeBtn) {
      const next = modeBtn.dataset.wrMode || "search";
      if (next !== wrState.mode) {
        wrState.mode = next;
        if (next === "rules") {
          renderPanSou();
          if (!wrState.at || Date.now() - wrState.at > 15000) loadWatchRules(false);
        } else {
          openPanSou();
        }
      }
      return true;
    }
    if (event.target.closest("#wrFormToggle") || event.target.closest("#wrFormCancel")) {
      wrState.formOpen = event.target.closest("#wrFormCancel") ? false : !wrState.formOpen;
      renderPanSou();
      return true;
    }
    if (event.target.closest("#wrRunAll")) {
      if (wrState.runningAll) return true;
      wrState.runningAll = true; renderPanSou();
      try {
        const ans = await LT_API.wrRun({});
        wrState.runningAll = false;
        if (ans && ans.ok) {
          if (Array.isArray(ans.rules)) wrState.rules = ans.rules;
          wrState.totalNew = Number(ans.total_new || 0);
          wrState.at = Date.now();
          toast(`巡检完成：检查 ${ans.checked || 0} 条规则，新发现 ${ans.new_found || 0} 条`);
        } else toast((ans && ans.error) || "巡检失败", true);
      } catch (error) {
        wrState.runningAll = false;
        if (error instanceof SignedOut) signedOut(); else toast("巡检失败", true);
      }
      renderPanSou();
      return true;
    }
    const wrRun = event.target.closest("[data-wr-run]");
    if (wrRun) {
      const id = wrRun.dataset.wrRun;
      if (!id || wrState.runningId) return true;
      wrState.runningId = id; renderPanSou();
      try {
        const ans = await LT_API.wrRun({ id });
        wrState.runningId = "";
        if (ans && ans.ok) {
          if (Array.isArray(ans.rules)) wrState.rules = ans.rules;
          wrState.totalNew = Number(ans.total_new || 0);
          wrState.at = Date.now();
          wrState.expandedId = id;
          toast(`巡检完成，新发现 ${ans.new_found || 0} 条`);
        } else toast((ans && ans.error) || "巡检失败", true);
      } catch (error) {
        wrState.runningId = "";
        if (error instanceof SignedOut) signedOut(); else toast("巡检失败", true);
      }
      renderPanSou();
      return true;
    }
    const wrToggle = event.target.closest("[data-wr-toggle]");
    if (wrToggle) {
      const id = wrToggle.dataset.wrToggle;
      const r = wrState.rules.find((x) => x.id === id);
      if (!r) return true;
      const nextEnabled = r.enabled === false;
      wrToggle.disabled = true;
      try {
        const ans = await LT_API.wrUpdate({ id, enabled: nextEnabled });
        if (ans && ans.ok && ans.rule) {
          wrState.rules = wrState.rules.map((x) => (x.id === id ? ans.rule : x));
          toast(nextEnabled ? "已启用规则" : "已停用规则");
        } else toast((ans && ans.error) || "更新失败", true);
      } catch (error) {
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      }
      renderPanSou();
      return true;
    }
    const wrHits = event.target.closest("[data-wr-hits]");
    if (wrHits) {
      const id = wrHits.dataset.wrHits;
      wrState.expandedId = wrState.expandedId === id ? "" : id;
      const r = wrState.rules.find((x) => x.id === id);
      renderPanSou();
      if (wrState.expandedId === id && r && Number(r.new_count || 0) > 0) {
        try {
          const ans = await LT_API.wrAck({ id });
          if (ans && ans.ok) {
            const dec = Number(r.new_count || 0);
            r.new_count = 0;
            if (ans.rule) wrState.rules = wrState.rules.map((x) => (x.id === id ? ans.rule : x));
            wrState.totalNew = Math.max(0, wrState.totalNew - dec);
            renderPanSou();
          }
        } catch (_) {}
      }
      return true;
    }
    const wrResolve = event.target.closest("[data-wr-resolve]");
    if (wrResolve) {
      const raw = wrHitMap.get(wrResolve.dataset.wrResolve);
      if (!raw) return true;
      const norm = Object.assign({}, raw);
      if ((!Array.isArray(norm.links) || !norm.links.length) && norm.url) {
        norm.links = [{ url: norm.url, passcode: norm.passcode || "", platform: norm.platform || "" }];
      }
      psCacheItems.set(norm.id || wrResolve.dataset.wrResolve, norm);
      openPsResolve(norm, 0);
      return true;
    }
    const wrDel = event.target.closest("[data-wr-del]");
    if (wrDel) {
      const id = wrDel.dataset.wrDel;
      if (wrDel.dataset.sure !== "1") {
        wrDel.dataset.sure = "1";
        wrDel.textContent = "确认删除？";
        setTimeout(() => { if (wrDel.isConnected) { wrDel.dataset.sure = ""; wrDel.textContent = "删除"; } }, 4000);
        return true;
      }
      wrDel.disabled = true;
      try {
        const ans = await LT_API.wrDelete({ id });
        if (ans && ans.ok) {
          const old = wrState.rules.find((x) => x.id === id);
          if (old && old.new_count) wrState.totalNew = Math.max(0, wrState.totalNew - Number(old.new_count || 0));
          wrState.rules = wrState.rules.filter((x) => x.id !== id);
          if (wrState.expandedId === id) wrState.expandedId = "";
          toast("已删除追更规则");
        } else toast((ans && ans.error) || "删除失败", true);
      } catch (error) {
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      }
      renderPanSou();
      return true;
    }
    return false;
  }

  // ---- 观影统计看板与 Canvas PNG 导出（#5，#/lib/stats）----
  const STATS_RANGES = [[7, "近 7 天"], [30, "近 30 天"], [90, "近 90 天"], [365, "近一年"], [0, "全部"]];

  function renderStats() {
    const box = $("statsBox");
    if (!box) return;
    const activeMonth = statsState.month || "";
    const recentMonths = typeof buildRecentMonths === "function" ? buildRecentMonths(new Date(), 6) : [];
    const rangeHTML = `<div class="chips" role="group" aria-label="统计时间范围">${STATS_RANGES.map(([d, label]) => `<button type="button" data-st-days="${d}" aria-pressed="${!activeMonth && statsState.days === d}">${label}</button>`).join("")}</div>`;
    const monthHTML = `<select class="field st-month-pick" id="stMonthPick" aria-label="月度报告"><option value="">月度报告</option>${recentMonths.map((m) => `<option value="${esc(m.value)}"${activeMonth === m.value ? " selected" : ""}>${esc(m.label)}</option>`).join("")}</select>`;
    const barHTML = `<div class="st-bar">${rangeHTML}<div class="st-bar-acts">${monthHTML}<button type="button" class="btn sm" id="stFresh">${ic("refresh", 15)}刷新</button><button type="button" class="btn sm pri" id="stExport"${statsState.data ? "" : " disabled"}>导出观影报告长图</button></div></div>`;
    if (statsState.busy && !statsState.data) {
      box.innerHTML = barHTML + `<p class="hint">正在汇总观影数据…</p>`;
      return;
    }
    if (statsState.error && !statsState.data) {
      box.innerHTML = barHTML + `<div class="fav-empty"><b>加载失败</b>${esc(statsState.error)}</div>`;
      return;
    }
    const d = statsState.data;
    if (!d) {
      box.innerHTML = barHTML + `<p class="hint">暂无统计数据</p>`;
      return;
    }
    const s = d.summary || {};
    const kpiHTML = `<div class="st-kpis">
      <div class="st-kpi"><span>观影总时长</span><b>${esc(formatWatchDuration(s.total_seconds))}</b><small>活跃 ${Number(s.active_days || 0)} 天</small></div>
      <div class="st-kpi"><span>观看条目数</span><b>${Number(s.total_items || 0)}</b><small>收藏 ${Number(s.favorites_count || 0)} 部</small></div>
      <div class="st-kpi"><span>完结打卡</span><b>${Number(s.finished_count || 0)}</b><small>书签 ${Number(s.bookmarks_count || 0)} 个</small></div>
      <div class="st-kpi"><span>连续打卡</span><b>${Number(s.streak_days || 0)} 天</b><small>片单 ${Number(s.playlists_count || 0)} 个</small></div>
    </div>`;
    const hourly = Array.isArray(d.hourly) && d.hourly.length === 24 ? d.hourly.map((x) => Number(x) || 0) : new Array(24).fill(0);
    const maxH = Math.max(0, ...hourly);
    const peakIdx = maxH > 0 ? hourly.indexOf(maxH) : -1;
    const hoursHTML = `<section class="st-card"><div class="st-card-h"><h3>24 小时观影时段</h3><small>${peakIdx >= 0 ? `最常在 ${String(peakIdx).padStart(2, "0")}:00 时段观看` : "暂无时段记录"}</small></div>
      <div class="st-hours">${hourly.map((val, h) => {
        const lv = statsHeatLevel(val, maxH);
        const pct = maxH > 0 ? Math.max(lv > 0 ? 12 : 4, Math.round((val / maxH) * 100)) : 4;
        const showLbl = h % 3 === 0 || h === 23;
        return `<div class="st-hcol" title="${String(h).padStart(2, "0")}:00 · ${val} 次"><span class="st-hbar" data-lv="${lv}" style="height:${pct}%"></span><em>${showLbl ? String(h).padStart(2, "0") : ""}</em></div>`;
      }).join("")}</div>
    </section>`;
    const plats = Array.isArray(d.platforms) ? d.platforms : [];
    const platHTML = `<section class="st-card"><div class="st-card-h"><h3>平台占比</h3><small>${plats.length ? `共 ${plats.length} 个平台` : "暂无平台数据"}</small></div>
      ${plats.length ? `<div class="st-plats">${plats.map((p) => {
        const pct = Math.max(0, Math.min(100, Number(p.pct) || 0));
        return `<div class="st-plat"><div class="st-plat-top"><b>${esc(p.label || p.site)}</b><span>${Number(p.count || 0)} 条 · ${esc(formatWatchDuration(p.seconds))} · ${pct.toFixed(pct % 1 ? 1 : 0)}%</span></div><div class="st-plat-bar"><i style="width:${pct}%"></i></div></div>`;
      }).join("")}</div>` : `<p class="hint">看完一些内容后这里会展示各平台占比。</p>`}
    </section>`;
    const genres = Array.isArray(d.top_genres) ? d.top_genres : [];
    const people = Array.isArray(d.top_people) ? d.top_people : [];
    const tasteHTML = `<div class="st-grid2">
      <section class="st-card"><div class="st-card-h"><h3>最爱类型</h3></div>
        ${genres.length ? `<div class="st-tags">${genres.map((g) => `<span class="st-tag">${esc(g.name)}<em>${Number(g.count || 0)}</em></span>`).join("")}</div>` : `<p class="hint">暂无类型标签</p>`}
      </section>
      <section class="st-card"><div class="st-card-h"><h3>最爱导演 / 演员</h3></div>
        ${people.length ? `<div class="st-tags">${people.map((p) => `<span class="st-tag people">${esc(p.name)}${p.role ? `<i>${esc(p.role)}</i>` : ""}<em>${Number(p.count || 0)}</em></span>`).join("")}</div>` : `<p class="hint">暂无演职人员统计</p>`}
      </section>
    </div>`;
    statsWallMap.clear();
    const wall = Array.isArray(d.finished_wall) ? d.finished_wall : [];
    const wallHTML = `<section class="st-card"><div class="st-card-h"><h3>完结打卡海报墙</h3><small>${wall.length} 部</small></div>
      ${wall.length ? `<div class="st-wall">${wall.map((w, i) => {
        const wid = w.id || `w-${i}`;
        statsWallMap.set(wid, w);
        const cover = w.art ? `<img src="${esc(w.art)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : art(w.title || "已完结", "p");
        const meta = [w.site || "", w.duration ? formatWatchDuration(w.duration) : ""].filter(Boolean).join(" · ");
        return `<button type="button" class="st-wcard" data-st-open="${esc(wid)}"><span class="st-wcover">${cover}</span><b>${esc(w.title || "未知标题")}</b>${meta ? `<small>${esc(meta)}</small>` : ""}</button>`;
      }).join("")}</div>` : `<p class="hint">当前时间范围内还没有完结打卡的作品。</p>`}
    </section>`;
    box.innerHTML = barHTML + kpiHTML + `<div class="st-grid2">${hoursHTML}${platHTML}</div>` + tasteHTML + wallHTML;
  }

  function exportStatsPng(filename) {
    const mm = statsState.month && /^(\d{4})-(\d{2})$/.exec(String(statsState.month).trim());
    const outName = filename || (mm ? `RooTV-观影月报-${statsState.month}.png` : "RooTV-观影报告.png");
    const d = statsState.data;
    if (!d) { toast("请先等待统计数据加载完成", true); return; }
    const W = 760, H = 980;
    const cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    const ctx = cv.getContext("2d");
    if (!ctx) { toast("浏览器不支持生成长图", true); return; }
    const rrect = (x, y, w, h, r) => {
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.arcTo(x + w, y, x + w, y + h, r);
      ctx.arcTo(x + w, y + h, x, y + h, r);
      ctx.arcTo(x, y + h, x, y, r);
      ctx.arcTo(x, y, x + w, y, r);
      ctx.closePath();
    };
    const bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, "#0b0b0d");
    bg.addColorStop(0.5, "#15151f");
    bg.addColorStop(1, "#0d0d14");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);
    const g1 = ctx.createRadialGradient(140, 90, 20, 140, 90, 340);
    g1.addColorStop(0, "rgba(255,107,61,0.28)");
    g1.addColorStop(1, "rgba(255,107,61,0)");
    ctx.fillStyle = g1; ctx.fillRect(0, 0, W, H);
    const g2 = ctx.createRadialGradient(640, 240, 20, 640, 240, 360);
    g2.addColorStop(0, "rgba(96,130,255,0.22)");
    g2.addColorStop(1, "rgba(96,130,255,0)");
    ctx.fillStyle = g2; ctx.fillRect(0, 0, W, H);

    rrect(32, 32, W - 64, H - 64, 28);
    ctx.fillStyle = "rgba(255,255,255,0.045)";
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.14)";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const font = '-apple-system, "PingFang SC", "Microsoft YaHei", sans-serif';
    const rangeObj = STATS_RANGES.find(([v]) => v === statsState.days);
    const rangeLabel = mm ? `${mm[1]} 年 ${Number(mm[2])} 月` : (rangeObj ? rangeObj[1] : `近 ${statsState.days} 天`);
    const reportTitle = mm ? `${mm[1]} 年 ${Number(mm[2])} 月观影月报` : "我的观影报告";
    const todayStr = new Date().toISOString().slice(0, 10);
    ctx.fillStyle = "#ff6b3d";
    ctx.font = `700 18px ${font}`;
    ctx.fillText("RooTV · 小鼠电视", 68, 92);
    ctx.fillStyle = "#f5f5f7";
    ctx.font = `800 44px ${font}`;
    ctx.fillText(reportTitle, 68, 150);
    ctx.fillStyle = "rgba(235,235,245,0.68)";
    ctx.font = `500 18px ${font}`;
    ctx.fillText(`${rangeLabel} · 生成于 ${todayStr}`, 68, 186);

    const s = d.summary || {};
    const kpis = [
      ["观影总时长", formatWatchDuration(s.total_seconds), "#ff6b3d"],
      ["观看条目数", `${Number(s.total_items || 0)} 条`, "#ffb05a"],
      ["完结打卡", `${Number(s.finished_count || 0)} 部`, "#34c76a"],
      ["连续打卡", `${Number(s.streak_days || 0)} 天`, "#60a5fa"],
    ];
    kpis.forEach(([lbl, val, color], idx) => {
      const col = idx % 2, row = Math.floor(idx / 2);
      const x = 68 + col * 320, y = 224 + row * 126;
      rrect(x, y, 304, 108, 20);
      ctx.fillStyle = "rgba(255,255,255,0.065)";
      ctx.fill();
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = "rgba(235,235,245,0.68)";
      ctx.font = `500 17px ${font}`;
      ctx.fillText(lbl, x + 24, y + 38);
      ctx.fillStyle = color;
      ctx.font = `800 34px ${font}`;
      ctx.fillText(val, x + 24, y + 84);
    });

    ctx.fillStyle = "rgba(235,235,245,0.65)";
    ctx.font = `500 16px ${font}`;
    ctx.fillText(`活跃 ${Number(s.active_days || 0)} 天  ·  收藏 ${Number(s.favorites_count || 0)} 部  ·  书签 ${Number(s.bookmarks_count || 0)} 个  ·  片单 ${Number(s.playlists_count || 0)} 个`, 68, 492);

    ctx.fillStyle = "#f5f5f7";
    ctx.font = `700 22px ${font}`;
    ctx.fillText("最常使用平台 TOP 3", 68, 548);
    const plats = (Array.isArray(d.platforms) ? d.platforms : []).slice(0, 3);
    const pColors = ["#ff6b3d", "#60a5fa", "#34c76a"];
    if (!plats.length) {
      ctx.fillStyle = "rgba(235,235,245,0.55)";
      ctx.font = `500 17px ${font}`;
      ctx.fillText("暂无平台数据", 68, 592);
    } else {
      plats.forEach((p, idx) => {
        const y = 582 + idx * 54;
        const pct = Math.max(0, Math.min(100, Number(p.pct) || 0));
        ctx.fillStyle = "#f5f5f7";
        ctx.font = `600 18px ${font}`;
        ctx.fillText(String(p.label || p.site || "未知"), 68, y);
        const rightTxt = `${formatWatchDuration(p.seconds)} · ${pct.toFixed(pct % 1 ? 1 : 0)}%`;
        ctx.fillStyle = "rgba(235,235,245,0.72)";
        ctx.textAlign = "right";
        ctx.fillText(rightTxt, W - 68, y);
        ctx.textAlign = "left";
        rrect(68, y + 12, W - 136, 12, 6);
        ctx.fillStyle = "rgba(255,255,255,0.1)";
        ctx.fill();
        if (pct > 0) {
          rrect(68, y + 12, Math.max(12, ((W - 136) * pct) / 100), 12, 6);
          ctx.fillStyle = pColors[idx % pColors.length];
          ctx.fill();
        }
      });
    }

    ctx.fillStyle = "#f5f5f7";
    ctx.font = `700 22px ${font}`;
    ctx.fillText("偏好类型", 68, 774);
    const genres = (Array.isArray(d.top_genres) ? d.top_genres : []).slice(0, 6);
    let gx = 68;
    ctx.font = `600 16px ${font}`;
    if (!genres.length) {
      ctx.fillStyle = "rgba(235,235,245,0.55)";
      ctx.fillText("暂无类型标签", 68, 814);
    } else {
      genres.forEach((g) => {
        const txt = `${g.name} (${g.count})`;
        const tw = ctx.measureText(txt).width + 28;
        if (gx + tw > W - 68) return;
        rrect(gx, 794, tw, 36, 18);
        ctx.fillStyle = "rgba(255,107,61,0.18)";
        ctx.fill();
        ctx.strokeStyle = "rgba(255,107,61,0.45)";
        ctx.stroke();
        ctx.fillStyle = "#ffb05a";
        ctx.fillText(txt, gx + 14, 818);
        gx += tw + 10;
      });
    }

    const hourly = Array.isArray(d.hourly) && d.hourly.length === 24 ? d.hourly.map((x) => Number(x) || 0) : new Array(24).fill(0);
    const maxH = Math.max(0, ...hourly);
    const peakIdx = maxH > 0 ? hourly.indexOf(maxH) : -1;
    ctx.fillStyle = "rgba(235,235,245,0.72)";
    ctx.font = `600 17px ${font}`;
    ctx.fillText(peakIdx >= 0 ? `观影高峰时段：${String(peakIdx).padStart(2, "0")}:00 – ${String((peakIdx + 1) % 24).padStart(2, "0")}:00` : "观影高峰时段：暂无记录", 68, 872);
    const barW = (W - 136 - 23 * 5) / 24;
    hourly.forEach((v, h) => {
      const lv = statsHeatLevel(v, maxH);
      const bh = maxH > 0 ? Math.max(4, Math.round((v / maxH) * 42)) : 4;
      const x = 68 + h * (barW + 5);
      const y = 924 - bh;
      rrect(x, y, barW, bh, 3);
      ctx.fillStyle = lv === 4 ? "#ff6b3d" : lv === 3 ? "rgba(255,107,61,0.75)" : lv === 2 ? "rgba(255,176,90,0.55)" : lv === 1 ? "rgba(255,255,255,0.28)" : "rgba(255,255,255,0.09)";
      ctx.fill();
    });

    ctx.fillStyle = "rgba(235,235,245,0.42)";
    ctx.font = `500 13px ${font}`;
    ctx.textAlign = "right";
    ctx.fillText("Generated by RooTV", W - 68, H - 46);

    const a = document.createElement("a");
    a.download = outName;
    a.href = cv.toDataURL("image/png");
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast(`已导出 ${outName}`);
  }

  // ---- 智能合集 / 系列电影合集 UI ----
  function libCollCollageHTML(covers, title) {
    const arr = (Array.isArray(covers) ? covers : []).filter(Boolean).slice(0, 4);
    if (arr.length >= 2) {
      const cells = [0, 1, 2, 3].map((i) => arr[i] ? `<img src="${esc(arr[i])}" alt="" loading="lazy">` : `<span class="coll-cell-empty"></span>`).join("");
      return `<div class="coll-collage">${cells}</div>`;
    }
    if (arr.length === 1) return `<div class="coll-collage single"><img src="${esc(arr[0])}" alt="" loading="lazy"></div>`;
    return `<div class="coll-collage single">${art(title || "合集", "p")}</div>`;
  }

  function libCollectionsActive() {
    const d = lib.collections.data;
    if (!d || !lib.collections.openId) return null;
    if (lib.collections.openType === "franchise") return (d.franchises || []).find((x) => x.id === lib.collections.openId) || null;
    return (d.smart || []).find((x) => x.id === lib.collections.openId) || null;
  }

  function libCollectionsHTML() {
    const c = lib.collections;
    if (c.busy && !c.data) return `<p class="hint">正在整理系列电影与智能合集…</p>`;
    if (c.error && !c.data) return `<div class="fav-empty"><b>加载失败</b>${esc(c.error)}<br><button type="button" class="btn sm" data-coll-fresh="1" style="margin-top:10px">重试</button></div>`;
    const d = c.data;
    if (!d) return `<p class="hint">正在加载…</p>`;
    const active = libCollectionsActive();
    if (active) {
      const isSmart = c.openType === "smart";
      const sub = isSmart ? (collectionRuleDesc(active.rule) || active.desc || "") : [active.year_span, `${Number(active.count || (active.items || []).length)} 部电影`].filter(Boolean).join(" · ");
      const items = Array.isArray(active.items) ? active.items : [];
      const canDel = isSmart && !active.builtin;
      const grid = items.length ? `<div class="pgrid">${items.map((it) => {
        const isShow = it.kind === "show";
        const attr = isShow ? `data-libshow="${esc(it.id)}"` : `data-libitem="${esc(it.id)}"`;
        const meta = [it.year || "", it.rating ? `豆瓣 ${it.rating}` : "", it.resolution || ""].filter(Boolean).join(" · ");
        return `<button type="button" class="pcard" ${attr}>
          <span class="art p">${art(it.title || "", "p")}${imgTag(it.art || "")}${it.rating ? `<span class="rat">${esc(it.rating)}</span>` : ""}</span>
          <span class="t">${esc(it.title || "")}</span>
          ${meta ? `<span class="s">${esc(meta)}</span>` : ""}
        </button>`;
      }).join("")}</div>` : `<p class="hint">这个合集暂时没有匹配的影片。</p>`;
      return `<div class="coll-detail">
        <div class="coll-dhead">
          <button type="button" class="ghost sm" data-coll-back="1">${ic("back", 16)}返回合集</button>
          <div class="coll-dtitle"><h2>${esc(active.name)}</h2>${sub ? `<p class="hint">${esc(sub)}</p>` : ""}</div>
          <div class="coll-dacts">
            <button type="button" class="btn pri sm" data-coll-play="1"${items.length ? "" : " disabled"}>▶ 顺序连播</button>
            ${canDel ? `<button type="button" class="ghost sm red" data-coll-del="${esc(active.id)}">删除合集</button>` : ""}
          </div>
        </div>
        ${grid}
      </div>`;
    }
    const form = c.formOpen ? `<form class="coll-form" id="collCreateForm" autocomplete="off">
      <div class="coll-form-grid">
        <label><span>合集名称</span><input class="field" name="name" maxlength="40" placeholder="例如：睡前高分短片" required></label>
        <label><span>种类</span><select class="field" name="kind"><option value="all">全部</option><option value="movie">电影</option><option value="show">剧集</option></select></label>
        <label><span>最低评分</span><input class="field" name="min_rating" type="number" min="0" max="10" step="0.1" placeholder="如 8.0"></label>
        <label><span>类型</span><input class="field" name="genre" maxlength="20" placeholder="如 科幻 / 悬疑"></label>
        <label><span>地区</span><input class="field" name="country" maxlength="20" placeholder="如 日本 / 美国"></label>
        <label><span>画质</span><select class="field" name="resolution"><option value="">不限</option><option value="4K">4K</option><option value="1080P">1080P</option></select></label>
        <label><span>最长分钟</span><input class="field" name="max_minutes" type="number" min="1" max="600" placeholder="如 100"></label>
        <label><span>年份起</span><input class="field" name="year_from" type="number" min="1900" max="2100" placeholder="如 2020"></label>
        <label><span>年份止</span><input class="field" name="year_to" type="number" min="1900" max="2100" placeholder="如 2026"></label>
        <label><span>最近天数</span><input class="field" name="recent_days" type="number" min="1" max="3650" placeholder="如 30"></label>
        <label class="coll-chk"><input type="checkbox" name="unwatched_only" value="1"><span>仅未看</span></label>
      </div>
      <div class="coll-form-acts"><button type="submit" class="btn sm pri"${c.saving ? " disabled" : ""}>${c.saving ? "创建中…" : "保存智能合集"}</button><button type="button" class="ghost sm" data-coll-form="0">取消</button></div>
    </form>` : "";
    const franchises = Array.isArray(d.franchises) ? d.franchises : [];
    const smart = Array.isArray(d.smart) ? d.smart : [];
    const bar = `<div class="coll-bar"><p class="hint">自动识别系列电影，并按规则动态聚合片库</p><div class="coll-bar-acts"><button type="button" class="btn sm" data-coll-fresh="1">${ic("refresh", 15)}刷新</button><button type="button" class="btn sm pri" data-coll-form="${c.formOpen ? "0" : "1"}">${c.formOpen ? "收起表单" : "+ 新建智能合集"}</button></div></div>`;
    const frHTML = `<section aria-label="系列电影合集"><div class="h2"><h2>系列电影合集</h2><small>${franchises.length}</small></div>
      ${franchises.length ? `<div class="coll-grid">${franchises.map((f) => `<button type="button" class="coll-card" data-coll-open="franchise" data-coll-id="${esc(f.id)}">
        ${libCollCollageHTML(f.covers, f.name)}
        <div class="coll-info"><b>${esc(f.name)}</b><small>${esc([f.year_span, `${Number(f.count || 0)} 部电影`].filter(Boolean).join(" · "))}</small></div>
      </button>`).join("")}</div>` : `<p class="hint">片库里暂无自动识别出的多部系列电影。</p>`}
    </section>`;
    const smHTML = `<section aria-label="智能规则合集"><div class="h2"><h2>智能规则合集</h2><small>${smart.length}</small></div>
      ${smart.length ? `<div class="coll-grid">${smart.map((s) => `<button type="button" class="coll-card smart" data-coll-open="smart" data-coll-id="${esc(s.id)}">
        ${libCollCollageHTML(s.covers, s.name)}
        <div class="coll-info"><div class="coll-top"><b>${esc(s.name)}</b><span class="coll-badge${s.builtin ? " bi" : ""}">${s.builtin ? "内置" : "自定义"}</span></div><small>${esc(collectionRuleDesc(s.rule) || s.desc || "")}</small><em>${Number(s.count || 0)} 条内容</em></div>
      </button>`).join("")}</div>` : `<p class="hint">暂无智能规则合集。</p>`}
    </section>`;
    return bar + form + frHTML + smHTML;
  }

  async function handleCollCreateSubmit(form) {
    if (lib.collections.saving) return;
    const fd = new FormData(form);
    const numOrUndef = (k) => { const v = String(fd.get(k) || "").trim(); return v === "" ? undefined : Number(v); };
    const body = {
      name: String(fd.get("name") || "").trim(),
      kind: String(fd.get("kind") || "all"),
      min_rating: numOrUndef("min_rating"),
      genre: String(fd.get("genre") || "").trim() || undefined,
      country: String(fd.get("country") || "").trim() || undefined,
      resolution: String(fd.get("resolution") || "").trim() || undefined,
      unwatched_only: fd.get("unwatched_only") === "1",
      max_minutes: numOrUndef("max_minutes"),
      year_from: numOrUndef("year_from"),
      year_to: numOrUndef("year_to"),
      recent_days: numOrUndef("recent_days"),
    };
    if (!body.name) { toast("请填写合集名称", true); return; }
    lib.collections.saving = true; renderLib();
    try {
      const ans = await LT_API.collCreate(body);
      lib.collections.saving = false;
      if (ans && ans.ok) {
        lib.collections.formOpen = false;
        lib.collections.at = 0;
        toast("已创建智能合集「" + body.name + "」");
        await loadLibCollections(true);
        return;
      }
      toast((ans && ans.error) || "创建失败", true);
    } catch (error) {
      lib.collections.saving = false;
      if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
    }
    renderLib();
  }

  // ---- 离线缓存中心 UI ----
  function libCacheHTML() {
    const c = lib.cache;
    if (c.busy && !c.data) return `<p class="hint">正在读取离线缓存状态…</p>`;
    if (c.error && !c.data) return `<div class="fav-empty"><b>加载失败</b>${esc(c.error)}<br><button type="button" class="btn sm" data-lcache-fresh="1" style="margin-top:10px">重试</button></div>`;
    const d = c.data;
    if (!d) return `<p class="hint">正在加载…</p>`;
    const pct = cacheBarPct(d.used_bytes, d.limit_bytes);
    const choices = Array.isArray(d.choices) && d.choices.length ? d.choices : [0, 5, 10, 30, 60];
    const fullGb = Number(d.full_gb || 0);
    const capHTML = isAdmin() ? `<div class="lcache-caps" role="group" aria-label="缓存容量上限">${choices.map((gb) => `<button type="button" class="lcache-cap${Number(gb) === fullGb ? " on" : ""}" data-lcache-gb="${Number(gb)}" aria-pressed="${Number(gb) === fullGb}">${Number(gb) === 0 ? "关" : `${Number(gb)} GB`}</button>`).join("")}</div>` : "";
    const items = Array.isArray(d.items) ? d.items : [];
    const sumHTML = `<div class="lcache-sum">
      <div class="lcache-sum-top">
        <div><h3>离线缓存中心 <span class="lcache-pill${d.enabled ? " on" : ""}">${d.enabled ? "已开启" : "已关闭"}</span></h3>
        <p class="hint">已用 <b>${esc(d.used_bytes ? formatBytes(d.used_bytes) : "0 MB")}</b> / 上限 <b>${esc(d.limit_bytes ? formatBytes(d.limit_bytes) : "关")}</b> · 磁盘剩余 <b>${esc(formatBytes(d.disk_free))}</b></p></div>
        <div class="lcache-sum-acts">
          <button type="button" class="btn sm" data-lcache-fresh="1">${ic("refresh", 15)}刷新</button>
          <button type="button" class="ghost sm red" data-lcache-dropall="1"${items.length || d.used_bytes ? "" : " disabled"}>清空全部缓存</button>
        </div>
      </div>
      <div class="lcache-bar"><i style="width:${pct}%"></i></div>
      <div class="lcache-sum-foot"><span>占用 ${pct}%</span>${capHTML}</div>
    </div>`;
    const rowsHTML = items.length ? `<div class="lcache-list">${items.map((it) => {
      const ipct = Math.max(0, Math.min(100, Number(it.pct) || 0));
      const stCls = it.done ? "done" : it.active ? "active" : it.queued ? "queued" : "part";
      const stLbl = it.done ? "已完成" : it.active ? "缓存中" : it.queued ? "排队中" : "部分缓存";
      const title = it.show ? `${it.show} · ${it.title || it.name}` : (it.title || it.name || it.id);
      const pid = reg({ id: "lib:" + it.id, title, subtitle: it.source || "", art: { url: it.art || "", ratio: "poster" }, play: { kind: "library", id: it.id, playable: it.playable !== false } });
      const thumb = it.art ? `<img src="${esc(it.art)}" alt="" loading="lazy">` : ic("play", 18);
      return `<div class="lcache-row">
        <span class="lcache-thumb">${thumb}</span>
        <div class="lcache-main">
          <div class="lcache-title"><b>${esc(title)}</b><span class="lcache-st ${stCls}">${stLbl}</span></div>
          <div class="lcache-itembar"><i style="width:${ipct}%"></i></div>
          <div class="lcache-meta"><span>${ipct.toFixed(ipct % 1 ? 1 : 0)}%</span><span>${esc(formatBytes(it.have))} / ${esc(formatBytes(it.size))}</span>${it.source ? `<span>${esc(it.source)}</span>` : ""}</div>
        </div>
        <div class="lcache-acts">
          ${it.playable !== false ? `<button type="button" class="btn pri sm" data-play="${esc(pid)}">播放</button>` : ""}
          <button type="button" class="ghost sm red" data-lcache-drop="${esc(it.id)}">清理</button>
        </div>
      </div>`;
    }).join("")}</div>` : `<div class="fav-empty"><b>当前没有离线缓存条目</b>在网盘电影或剧集详情页点击「提前缓存」或「整季提前缓存」即可在后台预取。</div>`;
    return sumHTML + rowsHTML;
  }

  async function handleLibToolsClick(ds, t) {
    if (ds.collFresh) { loadLibCollections(true); return true; }
    if (ds.collForm !== undefined) { lib.collections.formOpen = ds.collForm === "1"; renderLib(); return true; }
    if (ds.collOpen) { lib.collections.openType = ds.collOpen; lib.collections.openId = ds.collId || ""; renderLib(); return true; }
    if (ds.collBack) { lib.collections.openType = ""; lib.collections.openId = ""; renderLib(); return true; }
    if (ds.collPlay) {
      const active = libCollectionsActive();
      const playable = active && Array.isArray(active.items)
        ? active.items.filter((it) => it && it.playable !== false && (it.play || it.kind !== "show" || it.first_episode_id))
        : [];
      if (!playable.length) { toast("该合集没有可直接连播的项目", true); return true; }
      playCtx.list = playable.map((it) => ({
        id: "coll:" + it.id, title: it.title || "", subtitle: active.name || "合集",
        art: it.art ? { url: it.art, ratio: "poster" } : undefined,
        play: it.play || { kind: "library", id: it.first_episode_id || it.id, playable: true },
      }));
      playCtx.current = playCtx.list[0];
      const first = playCtx.list[0];
      play(first.play, null, first.title, first.art && first.art.url);
      return true;
    }
    if (ds.collDel) {
      if (t.dataset.sure !== "1") {
        t.dataset.sure = "1"; t.textContent = "确认删除？";
        setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "删除合集"; } }, 4000);
        return true;
      }
      t.disabled = true;
      try {
        const ans = await LT_API.collDelete({ id: ds.collDel });
        if (ans && ans.ok) {
          toast("已删除智能合集");
          lib.collections.openType = ""; lib.collections.openId = ""; lib.collections.at = 0;
          await loadLibCollections(true);
        } else toast((ans && ans.error) || "删除失败", true);
      } catch (error) {
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      }
      return true;
    }
    if (ds.lcacheFresh) { loadLibCache(true); return true; }
    if (ds.lcacheGb !== undefined) {
      const gb = Number(ds.lcacheGb);
      if (gb === 0 && lib.cache.data && (lib.cache.data.used_bytes || 0) > 0 && t.dataset.sure !== "1") {
        t.dataset.sure = "1"; t.textContent = "确定关闭？";
        setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "关"; } }, 4000);
        return true;
      }
      const ans = await libAdmin("api/admin/library/settings", { full_gb: gb }, t);
      if (ans && ans.ok) {
        toast(gb ? `已设置离线缓存上限：${gb} GB` : "已关闭离线缓存并清理");
        await Promise.all([loadLibCache(true), loadLib(true)]);
      }
      return true;
    }
    if (ds.lcacheDrop) {
      t.disabled = true;
      try {
        const ans = await LT_API.cacheDrop({ id: ds.lcacheDrop });
        if (ans && ans.ok) {
          toast(`已清理缓存（释放 ${formatBytes(ans.freed_bytes || 0)}）`);
          await loadLibCache(true);
        } else { t.disabled = false; toast((ans && ans.error) || "清理失败", true); }
      } catch (error) {
        t.disabled = false;
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      }
      return true;
    }
    if (ds.lcacheDropall) {
      if (t.dataset.sure !== "1") {
        t.dataset.sure = "1"; t.textContent = "确认清空全部？";
        setTimeout(() => { if (t.isConnected) { t.dataset.sure = ""; t.textContent = "清空全部缓存"; } }, 4000);
        return true;
      }
      t.disabled = true;
      try {
        const ans = await LT_API.cacheDrop({ all: true });
        if (ans && ans.ok) {
          toast(`已清空全部缓存（释放 ${formatBytes(ans.freed_bytes || 0)}）`);
          await loadLibCache(true);
        } else { t.disabled = false; toast((ans && ans.error) || "清空失败", true); }
      } catch (error) {
        t.disabled = false;
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      }
      return true;
    }
    if (ds.libcachePre) {
      t.disabled = true;
      try {
        const ans = await LT_API.cachePrefetch({ id: ds.libcachePre });
        if (ans && ans.ok) {
          lib.cache.at = 0;
          const msg = ans.done ? "该影片已完成缓存" : ans.started ? "已开始在后台提前缓存" : ans.queued ? "已加入离线缓存队列" : "已跳过（可能已关闭缓存）";
          toast(msg);
        } else toast((ans && ans.error) || "提前缓存失败", true);
      } catch (error) {
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      } finally { t.disabled = false; }
      return true;
    }
    if (ds.libcacheSeason && lib.data && lib.show) {
      const show = (lib.data.shows || []).find((s) => s.id === lib.show);
      if (!show) return true;
      const rows = show.season_rows || [];
      const targetEps = rows.length ? show.episodes.filter((e) => (e.season || 1) === libSeason(show).n) : (show.episodes || []);
      const ids = [];
      for (const e of targetEps) {
        const base = Array.isArray(e.versions) && e.versions.length ? e.versions[0] : e;
        if (base && base.id && base.playable !== false) ids.push(base.id);
        if (ids.length >= 20) break;
      }
      if (!ids.length) { toast("没有可提前缓存的剧集", true); return true; }
      t.disabled = true;
      try {
        const ans = await LT_API.cachePrefetch({ ids });
        if (ans && ans.ok) {
          lib.cache.at = 0;
          toast(`整季缓存：新增 ${ans.started || 0}，排队 ${ans.queued || 0}，完成 ${ans.done || 0}${ans.skipped ? `，跳过 ${ans.skipped}` : ""}`);
        } else toast((ans && ans.error) || "整季提前缓存失败", true);
      } catch (error) {
        if (error instanceof SignedOut) signedOut(); else toast("网络不通", true);
      } finally { t.disabled = false; }
      return true;
    }
    return false;
  }

  // ---- 私密片库保险箱 UI（#/lib/vault 与 #vaultSheet）----
  function renderVaultTab() {
    const box = $("vaultBox");
    if (!box) return;
    if (isGuest()) { box.innerHTML = `<div class="vault-gate"><b>访客模式无法使用保险箱</b></div>`; return; }
    const st = vault.status;
    if (!st.configured) {
      box.innerHTML = `<div class="vault-gate">${ic("lock", 36)}<b>还没有启用私密片库保险箱</b><p>设置 4–8 位数字 PIN 码后，可将片库影片、剧集或收藏移入保险箱，锁定状态下会自动从首页、片库与收藏中隐藏。</p><button type="button" class="btn pri" data-vault-open="setup">设置 PIN 码启用</button></div>`;
      return;
    }
    const head = `<div class="vault-bar"><div class="vault-bar-title">${ic(st.unlocked ? "unlock" : "lock", 22)}<div><b>私密片库保险箱</b><small>${st.unlocked ? `已解锁 · 共 ${vault.items.length} 项 · ${st.auto_lock_min} 分钟自动上锁` : `已锁定 · ${st.count || 0} 项已隐藏`}</small></div></div>
      <div class="vault-bar-acts">${st.unlocked
        ? `<button type="button" class="ghost sm" data-vault-lock="1">立即上锁</button><button type="button" class="ghost sm" data-vault-open="manage">管理设置</button>`
        : `<button type="button" class="btn pri sm" data-vault-open="unlock">解锁保险箱</button>${vaultHasTouchID() && st.biometric_enabled ? `<button type="button" class="ghost sm" data-vault-bio-unlock="1">Touch ID 解锁</button>` : ""}`
      }</div></div>`;
    if (!st.unlocked) {
      box.innerHTML = head + `<div class="vault-gate">${ic("lock", 36)}<b>内容已加密隐藏</b><p>输入 PIN 码${vaultHasTouchID() && st.biometric_enabled ? "或使用 Touch ID " : ""}解锁后查看并播放私密条目。按 ⌘⇧H 老板键会自动上锁。</p><button type="button" class="btn pri" data-vault-open="unlock">解锁查看</button></div>`;
      return;
    }
    if (!vault.items.length) {
      box.innerHTML = head + `<div class="vault-gate">${ic("unlock", 36)}<b>保险箱还是空的</b><p>在片库、首页继续观看或收藏的任意卡片上右键选择「移入私密保险箱」。</p></div>`;
      return;
    }
    box.innerHTML = head + `<div class="vault-grid">${vault.items.map((it) => {
      const thumb = it.cover ? `<img src="${esc(it.cover)}" alt="" loading="lazy">` : ic("lock", 22);
      return `<div class="vault-card"><div class="vthumb">${thumb}</div><b title="${esc(it.title || it.key)}">${esc(it.title || it.key)}</b>
        <div class="vault-card-acts"><button type="button" class="btn pri sm" data-vault-play="${esc(it.key)}" data-vault-kind="${esc(it.kind)}" data-vault-title="${esc(it.title || "")}" data-vault-cover="${esc(it.cover || "")}">播放</button><button type="button" class="ghost sm red" data-vault-rm="${esc(it.key)}">移出</button></div></div>`;
    }).join("")}</div>`;
  }

  function openVaultSheet(mode) {
    const body = $("vaultSheetBody"), title = $("vaultSheetTitle"), sub = $("vaultSheetSub");
    if (!body) return;
    const st = vault.status;
    if (mode === "setup") {
      title.textContent = "启用私密保险箱";
      sub.textContent = "PIN 码使用加盐 PBKDF2-SHA256 哈希保存，不存明文";
      body.innerHTML = `<form class="vault-form" id="vaultForm" data-mode="setup">
        <label>设置 4–8 位数字 PIN 码<input type="password" inputmode="numeric" pattern="[0-9]{4,8}" maxlength="8" name="pin" class="vault-pin-input" required autocomplete="new-password" placeholder="••••"></label>
        <label>自动锁定时间（分钟）<input type="number" name="auto_lock_min" min="1" max="120" value="${esc(String(st.auto_lock_min || 15))}" class="field"></label>
        <div class="vault-acts"><button type="submit" class="btn pri">保存并解锁</button></div>
      </form>`;
    } else if (mode === "unlock") {
      title.textContent = "解锁私密保险箱";
      sub.textContent = "连续输错 5 次将锁定 5 分钟";
      body.innerHTML = `<form class="vault-form" id="vaultForm" data-mode="unlock">
        <label>输入 PIN 码<input type="password" inputmode="numeric" maxlength="8" name="pin" class="vault-pin-input" required autocomplete="current-password" placeholder="••••"></label>
        <div class="vault-acts"><button type="submit" class="btn pri">解锁</button>${vaultHasTouchID() && st.biometric_enabled ? `<button type="button" class="ghost" data-vault-bio-unlock="1">使用 Touch ID 解锁</button>` : ""}</div>
      </form>`;
    } else {
      title.textContent = "管理私密保险箱";
      sub.textContent = "可修改 PIN、绑定 Touch ID 或停用保险箱";
      body.innerHTML = `<form class="vault-form" id="vaultForm" data-mode="change">
        <label>原 PIN 码<input type="password" inputmode="numeric" maxlength="8" name="old_pin" class="vault-pin-input" required placeholder="••••"></label>
        <label>新 PIN 码（4–8 位数字）<input type="password" inputmode="numeric" maxlength="8" name="pin" class="vault-pin-input" required placeholder="••••"></label>
        <label>自动锁定时间（分钟）<input type="number" name="auto_lock_min" min="1" max="120" value="${esc(String(st.auto_lock_min || 15))}" class="field"></label>
        <div class="vault-acts"><button type="submit" class="btn pri">更新 PIN</button>
          ${vaultHasTouchID() ? `<button type="button" class="ghost" data-vault-bio-enroll="1">${st.biometric_enabled ? "重新绑定 Touch ID" : "绑定 Touch ID"}</button>${st.biometric_enabled ? `<button type="button" class="ghost" data-vault-bio-clear="1">解绑 Touch ID</button>` : ""}` : ""}
          <button type="button" class="ghost red" data-vault-disable="1">停用保险箱</button>
        </div>
      </form>`;
    }
    openSheet($("vaultSheet"));
    const inp = body.querySelector("input");
    if (inp) setTimeout(() => inp.focus(), 60);
  }

  function bindLibToolsEvents() {
    if ($("statsBox")) {
      $("statsBox").addEventListener("change", (event) => {
        const pick = event.target.closest("#stMonthPick");
        if (pick) {
          const val = String(pick.value || "").trim();
          loadStats(statsState.days, true, val);
        }
      });
      $("statsBox").addEventListener("click", (event) => {
        const dBtn = event.target.closest("[data-st-days]");
        if (dBtn) {
          loadStats(Number(dBtn.dataset.stDays || 0), true, "");
          return;
        }
        if (event.target.closest("#stFresh")) {
          loadStats(statsState.days, true, statsState.month || "");
          return;
        }
        if (event.target.closest("#stExport")) {
          exportStatsPng();
          return;
        }
        const open = event.target.closest("[data-st-open]");
        if (open) {
          const w = statsWallMap.get(open.dataset.stOpen);
          if (w && w.id && w.site === "library") {
            lib.show = ""; lib.item = w.id; location.hash = "#/lib/local";
          }
        }
      });
    }
    if ($("vaultBox")) {
      $("vaultBox").addEventListener("click", (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        if (b.dataset.vaultOpen) openVaultSheet(b.dataset.vaultOpen);
        else if (b.dataset.vaultLock) vaultLock(false);
        else if (b.dataset.vaultBioUnlock) postNativeVault({ action: "vaultBiometricUnlock", account: (me && me.name) || "default" });
        else if (b.dataset.vaultRm) vaultRemoveItem(b.dataset.vaultRm);
        else if (b.dataset.vaultPlay) {
          const key = b.dataset.vaultPlay;
          if (key.startsWith("lib:")) play({ kind: "library", id: key.slice(4), playable: true }, null, b.dataset.vaultTitle, b.dataset.vaultCover);
          else if (key.startsWith("show:")) { lib.show = key.slice(5); location.hash = "#/lib/local"; }
          else toast("已解锁，可在原列表播放");
        }
      });
    }
    if ($("vaultSheetBody")) {
      $("vaultSheetBody").addEventListener("submit", async (e) => {
        const form = e.target.closest("#vaultForm");
        if (!form) return;
        e.preventDefault();
        const fd = new FormData(form);
        const mode = form.dataset.mode;
        const pin = String(fd.get("pin") || "").trim();
        try {
          let ans;
          if (mode === "setup") ans = await LT_API.vaultSetup({ pin, auto_lock_min: Number(fd.get("auto_lock_min") || 15) });
          else if (mode === "change") ans = await LT_API.vaultSetup({ pin, old_pin: String(fd.get("old_pin") || "").trim(), auto_lock_min: Number(fd.get("auto_lock_min") || 15) });
          else ans = await LT_API.vaultUnlock({ pin });
          if (!ans || ans.ok === false) { toast((ans && ans.error) || "操作失败", true); return; }
          closeSheets();
          await loadVaultStatus(true);
          toast(mode === "unlock" ? "保险箱已解锁" : "保险箱设置已保存");
        } catch (_) { toast("网络请求失败", true); }
      });
      $("vaultSheetBody").addEventListener("click", async (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        const account = (me && me.name) || "default";
        if (b.dataset.vaultBioUnlock) {
          postNativeVault({ action: "vaultBiometricUnlock", account });
        } else if (b.dataset.vaultBioEnroll) {
          try {
            const ans = await LT_API.vaultBioEnroll();
            if (!ans || !ans.token) { toast((ans && ans.error) || "绑定失败，请先解锁", true); return; }
            postNativeVault({ action: "vaultBiometricEnroll", account, token: ans.token });
          } catch (_) { toast("绑定请求失败", true); }
        } else if (b.dataset.vaultBioClear) {
          await LT_API.vaultBioClear().catch(() => {});
          postNativeVault({ action: "vaultBiometricClear", account });
        } else if (b.dataset.vaultDisable) {
          const form = $("vaultForm");
          const oldPin = form ? String(new FormData(form).get("old_pin") || "").trim() : "";
          if (!oldPin) { toast("请先在「原 PIN 码」框中输入当前 PIN"); return; }
          const ans = await LT_API.vaultDisable({ pin: oldPin });
          if (!ans || ans.ok === false) { toast((ans && ans.error) || "停用失败", true); return; }
          closeSheets();
          await loadVaultStatus(true);
          toast("已停用私密保险箱");
        }
      });
    }
  }

  bindLibToolsEvents();

  window.__rootvLibTools = {
    __ready: true,
    WR_PLATS,
    WR_QUALS,
    WR_INTERVALS,
    STATS_RANGES,
    wrModeSwitchHTML,
    renderWatchRulesHTML,
    handleWatchRuleSubmit,
    handleWatchRuleClick,
    renderStats,
    exportStatsPng,
    exportStatsReport: exportStatsPng,
    libCollCollageHTML,
    libCollectionsActive,
    libCollectionsHTML,
    handleCollCreateSubmit,
    libCacheHTML,
    handleLibToolsClick,
    renderVaultTab,
    openVaultSheet,
  };
})();
