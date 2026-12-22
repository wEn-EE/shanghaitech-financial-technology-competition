/* Shared by the main application and the offline case reader. */
const AssetLinkage = {
  props: {
    clock: String, assets: Array, choice: Object, pending: Boolean,
    standalone: Boolean, state: Object,
  },
  emits: ["update:choice", "set-date", "replay"],
  data() {
    return { proof: {}, result: null, error: "", loading: false, sequence: 0 };
  },
  computed: {
    available() {
      return this.assets.filter(a => a.asset_id && ["close", "yield"].includes(a.field));
    },
    query() {
      if (this.pending || !this.clock) return "";
      return new URLSearchParams({ as_of: this.clock, ...this.choice }).toString();
    },
    ready() {
      return this.result && !this.loading && !this.pending && !this.error;
    },
    cellMap() {
      const map = {};
      for (const item of this.result?.matrix || []) {
        map[item.a + "/" + item.b] = map[item.b + "/" + item.a] = item;
      }
      return map;
    },
    selected() {
      const { a, b } = this.choice;
      return this.cellMap[a + "/" + b];
    },
    reading() {
      const { recent, previous, window: n } = this.result;
      const x = recent.r, y = previous.r;
      if (recent.n < n) return "仅有 " + recent.n + " 期共同变化，需满 " + n + " 期。";
      if (x == null) return "至少一方在窗口内没有变化，相关系数无定义。";
      const meaning = r => Math.abs(r) < .005 ? "接近零" : r > 0 ? "正相关" : "负相关";
      if (y == null) return "最近 " + n + " 期" + meaning(x) + "，前一段暂无可比数值。";
      if (meaning(x) !== meaning(y)) return "前 " + n + " 期" + meaning(y) + "，近 " + n + " 期" + meaning(x);
      if (Math.abs(x - y) < .005) return "两段相关系数基本持平";
      return "两段均" + meaning(x) + "，近 " + n + " 期联动" +
        (Math.abs(x) > Math.abs(y) ? "增强" : "减弱");
    },
    samples() {
      const s = this.result;
      return s.rows.slice().reverse().map((r, i) => ({
        ...r, period: i < s.window ? "近期" : "前期",
        peak: s.sensitivity?.omitted?.end === r.end,
      }));
    },
    check() { return this.result?.sensitivity; },
  },
  watch: {
    query: { immediate: true, handler() { this.load(); } },
  },
  beforeUnmount() {
    this.sequence++;
    this.cancel?.abort();
    this.observer?.disconnect();
    dispose(this.$refs.plot);
  },
  methods: {
    time: v => v?.slice(0, 19).replace("T", " "),
    signed(v, digits = 2) {
      if (v == null) return "—";
      const rounded = Number(v.toFixed(digits));
      return (rounded > 0 ? "+" : rounded < 0 ? "−" : "") + Math.abs(rounded).toFixed(digits);
    },
    unit: a => a.field === "yield" ? " 基点" : "%",
    range: row => row.n ? row.start + " 至 " + row.end : "暂无共同报价",
    choose(patch) { this.$emit("update:choice", { ...this.choice, ...patch }); },
    example() {
      this.choose({ a: "SPX.GI", b: "000300.SH", window: 20 });
      this.$emit("set-date", "2025-04-08");
    },
    cell(i, j) { return this.cellMap[i.asset_id + "/" + j.asset_id]; },
    title(i, j) {
      const c = this.cell(i, j);
      return [i.name, j.name, this.signed(c.r), this.range(c), c.n + " 期"].join(" · ");
    },
    tone(r) {
      if (r == null || Math.abs(r) < .005) return "";
      const level = Math.min(3, Math.floor(Math.abs(r) * 4));
      return (r < 0 ? "lk-neg-" : "lk-pos-") + level;
    },
    async expand(event, key, url) {
      if (!event.target.open || this.proof[key]?.data || this.proof[key]?.busy) return;
      const proof = this.proof;
      proof[key] = {busy: true};
      try {
        const data = await request("/api/context/linkage/" + url);
        proof[key] = {data};
      } catch (e) {
        proof[key] = {error: e.message + "。收起再展开可重试。"};
      }
    },
    quoteUrl(row) {
      return "quotes?" + new URLSearchParams({a:this.choice.a, b:this.choice.b,
        start:row.start, end:row.end, as_of:this.clock});
    },
    async load() {
      this.proof = {};
      this.cancel?.abort();
      const seq = ++this.sequence;
      this.error = "";
      this.loading = true;
      if (!this.query) return;
      const controller = this.cancel = new AbortController();
      try {
        const data = await request("/api/context/linkage?" + this.query, { signal: controller.signal });
        if (seq !== this.sequence) return;
        this.result = data;
        this.loading = false;
        await Vue.nextTick();
        if (seq !== this.sequence || !this.$refs.plot) return;
        this.draw();
        if (!this.observer) {
          this.observer = new ResizeObserver(() => {
            const el = this.$refs.plot;
            if (el && el.clientWidth) echarts.getInstanceByDom(el)?.resize();
          });
          this.observer.observe(this.$refs.plot);
        }
      } catch (e) {
        if (seq === this.sequence) {
          this.loading = false;
          this.error = "读取联动记录失败。" + e.message;
        }
      }
    },
    draw() {
      const s = this.result, rows = s.trend;
      if (!rows.length || s.recent.r == null) {
        echarts.getInstanceByDom(this.$refs.plot)?.clear();
        return;
      }
      const chart = chartAt(this.$refs.plot);
      chart.resize();
      const days = rows.map(r => r.date);
      const labels = new Set([0, Math.floor(rows.length / 2), rows.length - 1]);
      const last = rows.length - 1;
      chart.setOption({
        animation: false,
        grid: { top: 12, left: 41, bottom: 30, right: 24 },
        tooltip: {
          trigger: "axis", confine: true, renderMode: "richText",
          formatter: items => {
            const row = rows[items[0]?.dataIndex];
            return row ? row.date + "  ·  " + s.window + " 期相关系数  " + this.signed(row.r, 3) : "";
          },
        },
        xAxis: {
          type: "category", data: days, boundaryGap: false,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { interval: i => labels.has(i), hideOverlap: true, color: "#526963",
            formatter: d => d.slice(5).replace("-", "/") },
        },
        yAxis: { type: "value", min: -1, max: 1, interval: .5,
          axisLabel: { color: "#526963", formatter: v => v > 0 ? "+" + v : String(v) },
          splitLine: { lineStyle: { color: "#e1e7de" } } },
        series: [{
          type: "line", data: rows.map(r => r.r), showSymbol: rows.length === 1,
          lineStyle: { width: 2.6, color: "#17645a" }, itemStyle: { color: "#17645a" },
          markLine: { silent: true, symbol: "none", label: { show: false },
            lineStyle: { color: "#778a81", type: "dashed" }, data: [{ yAxis: 0 }] },
          markPoint: { symbol: "circle", symbolSize: 10, label: { show: false },
            itemStyle: { borderColor: "#fffefa", borderWidth: 2 },
            data: [{ coord: [last, s.recent.r] }] },
        }],
      }, true);
    },
    download() {
      const s = this.result;
      const csv = [
        ["决策时间 UTC", "窗口", "起点", "终点", ...s.pair.map(a => a.name + (a.field === "yield" ? "变化(基点)" : "对数收益率(%)")), "影响最大"],
        ...this.samples.slice().reverse().map(r =>
          [s.as_of, r.period, r.start, r.end, r.x, r.y, r.peak ? "是" : ""]),
      ];
      const blob = new Blob(["\uFEFF" + csv.map(row => row.join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = ["观澜联动", s.as_of.slice(0, 10), ...s.pair.map(x => x.asset_id), s.window].join("_") + ".csv";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    },
  },
  template: `
    <section class="linkage" :aria-busy="loading || pending">
      <div class="lk-tools">
        <label v-for="(key,index) in ['a','b']" :key="key">
          <span>{{ index ? '对比资产' : '观察资产' }}</span>
          <select :aria-label="index ? '对比资产' : '观察资产'" :value="choice[key]"
            @change="choose({[key]: $event.target.value})">
            <option v-for="a in available" :key="a.asset_id" :value="a.asset_id"
              :disabled="a.asset_id===choice[index ? 'a' : 'b']">{{a.name}}</option>
          </select>
        </label>
        <div class="switch" role="group" aria-label="计算窗口">
          <button v-for="n in [20,60]" :key="n" :class="{chosen: choice.window===n}"
            :aria-pressed="choice.window===n" @click="choose({window:n})">{{n}} 期</button>
        </div>
        <button class="solid lk-example" v-if="!standalone" @click="example">回看 2025 年 4 月 8 日</button>
        <button class="lk-example" v-else @click="$emit('set-date',clock.slice(0,10))">恢复本例组合</button>
      </div>
      <div class="lk-clock">
        <span>数据截止 {{time(clock)}} UTC <b v-if="state && !pending"> · {{state.state_name}} · 冲击 {{Number(state.shock_score).toFixed(1)}} / 100</b></span>
        <button v-if="!standalone" @click="$emit('replay')">查看同期市场状态 →</button>
      </div>
      <p class="load" v-if="loading || pending" role="status">正在对齐两地行情…</p>
      <p v-if="error" class="notice" role="alert">{{error}} <button @click="load">重试</button></p>
      <div v-if="result" v-show="ready">
        <div class="lk-pair">
          <article class="panel lk-analysis">
            <span class="kicker">PAIR ANALYSIS</span>
            <h2 aria-live="polite">{{reading}}</h2>
            <div class="lk-stats">
              <div v-for="(w,i) in [result.previous,result.recent]" :key="i">
                <span>{{i ? '最近' : '此前'}} {{result.window}} 期</span>
                <strong>{{signed(w.r)}}</strong>
                <small>{{range(w)}}</small>
              </div>
              <div v-if="check?.omitted">
                <span>去掉影响最大的一期</span>
                <strong>{{signed(check.without)}}</strong>
                <small>剩余 {{result.window - 1}} 期</small>
              </div>
            </div>
            <div v-show="result.recent.r != null" class="lk-trend">
              <div class="lk-plot-head">
                <b>{{result.window}} 期滚动相关系数</b>
                <span v-if="result.trend.length">{{result.trend[0].date}} 至 {{result.trend.at(-1).date}}</span>
              </div>
              <div ref="plot" class="lk-plot" role="img" :aria-label="reading + '，滚动数据见下方明细'"></div>
            </div>
            <div class="lk-check" v-if="check?.omitted">
              <b>哪一期影响最大？</b>
              <span>{{check.omitted.start}} 至 {{check.omitted.end}}</span>
              <p>{{result.pair[0].name}} {{signed(check.omitted.x)}}{{unit(result.pair[0])}}，
                {{result.pair[1].name}} {{signed(check.omitted.y)}}{{unit(result.pair[1])}}。
                每次去掉一期，系数范围为 {{signed(check.min)}} 至 {{signed(check.max)}}。</p>
              <details v-if="!standalone" :key="query" @toggle="expand($event,'quotes',quoteUrl(check.omitted))">
                <summary>核对起止日的四条原始报价</summary>
                <p v-if="proof.quotes?.error" role="alert">{{proof.quotes.error}}</p>
                <p v-else-if="!proof.quotes?.data">正在查找报价…</p>
                <div class="lk-proof" v-for="q in proof.quotes?.data?.items || []" :key="q.asset_id+q.date">
                  <b>{{q.date}} · {{q.name}}　{{q.value}}{{q.field==='yield'?'%':''}}</b>
                  <small>{{time(q.available_at)}} UTC 可见 · 来源 #{{q.source_id}} · {{q.path}}</small>
                </div>
              </details>
            </div>
            <p v-else-if="check?.undefined" class="lk-check">逐期剔除后有 {{check.undefined}} 次出现零方差，无法计算完整范围。</p>
            <p v-else class="lk-check">可以切到较晚的日期，或选择其他资产。</p>
          </article>
          <article class="panel lk-map">
            <span class="kicker">CROSS-ASSET MATRIX</span>
            <h2>核心资产联动矩阵</h2>
            <p class="caption">选择任一格，查看这对资产最近 {{result.window}} 期的关系。</p>
            <div class="lk-scroll" role="region" aria-label="七个标的的相关矩阵" tabindex="0">
              <table class="lk-grid">
                <thead><tr><th scope="col">标的</th>
                  <th v-for="i in result.core" :key="i.asset_id" scope="col" :title="i.name">{{i.short}}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="(i,row) in result.core" :key="i.asset_id">
                    <th scope="row" :title="i.name">{{i.short}}</th>
                    <td v-for="(j,col) in result.core" :key="j.asset_id">
                      <span v-if="row===col" class="lk-self">·</span>
                      <button v-else :class="tone(cell(i,j).r)" :aria-label="title(i,j)" :title="title(i,j)"
                        :aria-pressed="cell(i,j)===selected" @click="choose({a:i.asset_id,b:j.asset_id})">
                        {{signed(cell(i,j).r)}}
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="lk-scale"><span>−1 反向</span><i></i><span>0</span><i></i><span>+1 同向</span></div>
            <p class="caption">各格按两地共有报价日计算，结束日期可能不同。美债取美国 10 年期国债收益率的变化，黄金取 COMEX 期货，原油取 WTI。</p>
          </article>
        </div>
        <article class="panel lk-news">
          <div class="panel-head">
            <div>
              <span class="kicker">SOURCE ARCHIVE</span>
              <h2>当时能看到的新闻</h2>
            </div>
            <span class="caption">匹配近 72 小时可见的新闻标题 · 最多 3 条 · 供核对市场背景</span>
          </div>
          <p class="caption" v-if="!result.news.length">截止当时，近 72 小时的新闻库中没有匹配这对资产的标题。</p>
          <details v-for="item in result.news" :key="query+item.id"
            @toggle="!standalone && expand($event,item.id,'article/'+item.id+'?as_of='+encodeURIComponent(clock))">
            <summary>
              <span>{{item.title}}</span>
              <small>{{item.publisher || '新闻库'}} · {{time(item.available_at)}} UTC 可见</small>
            </summary>
            <p class="lk-proof">{{proof[item.id]?.data?.body || item.excerpt}}</p>
            <small v-if="proof[item.id]?.data" class="lk-proof">本地原文 · {{proof[item.id].data.path}}</small>
            <small v-if="proof[item.id]?.error" role="alert">当前仅展示摘要。{{proof[item.id].error}}</small>
            <small>匹配词 {{item.terms.join('、')}} · {{time(item.published_at)}} UTC 发布 · 来源 #{{item.source_id}} · 记录 #{{item.id}}</small>
          </details>
        </article>
        <article class="panel lk-method">
          <div class="panel-head">
            <h2>计算依据</h2>
            <button @click="download" :disabled="!samples.length">导出 {{samples.length}} 期样本 CSV</button>
          </div>
          <p>先找两边都有报价的日期，再计算相邻日期之间的变化。一期可能跨过周末或休市日。各市场收盘时间有时差，这里按交易日期比较。</p>
          <p>价格取对数收益率（%），国债收益率取变化量（基点）。用皮尔逊相关系数衡量两者的同向或反向程度。这里以两项资产的共同报价日划分区间。市场总览的相关性指标采用各市场本地收益率，再取多对资产的中位数。前后两段各取 {{result.window}} 期，样本不重叠。滚动曲线每次向前移动一期。</p>
          <p v-if="result.invalid.length" class="lk-warn">缺失值或非正价格影响了 {{result.invalid.length}} 个区间，已跳过
            {{result.invalid.map(x => x.start + ' 至 ' + x.end).join('、')}}。</p>
          <details v-if="samples.length">
            <summary>查看 {{samples.length}} 期变化明细</summary>
            <div class="lk-scroll" tabindex="0" role="region" aria-label="样本变化明细">
              <table class="qualitytable">
                <thead><tr><th>分段</th><th>起点</th><th>终点</th><th v-for="a in result.pair">{{a.name}}</th></tr></thead>
                <tbody><tr v-for="r in samples" :key="r.end" :class="{'lk-peak':r.peak}">
                  <td>{{r.period}} {{r.peak ? '· 影响最大' : ''}}</td><td>{{r.start}}</td><td>{{r.end}}</td>
                  <td>{{signed(r.x,4)}}{{unit(result.pair[0])}}</td><td>{{signed(r.y,4)}}{{unit(result.pair[1])}}</td>
                </tr></tbody>
              </table>
            </div>
          </details>
          <details v-if="result.trend.length">
            <summary>查看 {{result.trend.length}} 个滚动相关系数</summary>
            <div class="lk-scroll" tabindex="0" role="region" aria-label="滚动数据明细">
              <table class="qualitytable"><thead><tr><th>区间结束日</th><th>相关系数</th></tr></thead>
                <tbody><tr v-for="row in result.trend" :key="row.date"><td>{{row.date}}</td><td>{{signed(row.r,5)}}</td></tr></tbody>
              </table>
            </div>
          </details>
        </article>
      </div>
    </section>
  `,
};
