"""Translate UI values at render time, preserving protocol and storage values."""

import json
import re
from datetime import UTC, datetime

from django import template
from django.utils.html import format_html

from .. import zh_hant
from ..i18n import HANT

register = template.Library()


@register.simple_tag
def instant(value, precision="minute"):
    """Emit a UTC instant from an aware datetime or a market timestamp in ms."""
    if value is None:
        return "—"
    if isinstance(value, int):
        value = datetime.fromtimestamp(value / 1000, UTC)
    if not isinstance(value, datetime) or value.tzinfo is None:
        return "—"
    utc = value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    return format_html(
        '<time datetime="{}" data-utc="{}" data-precision="{}">{}</time>',
        utc, utc, precision, utc,
    )


# Persisted value -> English and Japanese display strings.
_VALUES = {
    "已停止": ("Stopped", "停止中"),
    "等待预检": ("Awaiting preflight", "事前チェック待ち"),
    "运行中": ("Running", "稼働中"),
    "暂停": ("Paused", "一時停止"),
    "采集中": ("Collecting", "収集中"),
    "待核验": ("Awaiting verification", "検証待ち"),
    "已封存": ("Archived", "アーカイブ済み"),
    "仅数据": ("Data only", "データのみ"),
    "已取消": ("Cancelled", "取り消し済み"),
    "等待": ("Queued", "待機中"),
    "完成": ("Completed", "完了"),
    "失败": ("Failed", "失敗"),
    "待发送": ("Pending", "送信待ち"),
    "已过期": ("Expired", "期限切れ"),
    "发送中": ("Sending", "送信中"),
    "已发送": ("Sent", "送信済み"),
    "结果未知": ("Unknown outcome", "結果不明"),
    "检测到旧版校时检查，请重建 collector 容器": ("Legacy clock check detected. Recreate the collector container.", "旧版の時刻同期チェックを検出しました。collector コンテナを再作成してください。"),
    "未收到近期心跳，请检查 collector 容器": ("No recent heartbeat. Check the collector container.", "最近のハートビートがありません。collector コンテナを確認してください。"),
    "发布签名与当前版本或公钥不匹配": ("The release signature does not match the version or public key.", "リリース署名が現在のバージョンまたは公開鍵と一致しません。"),
    "缺少 release.sig 或签名所需的版本文件": ("Missing release.sig or a required release file.", "release.sig または署名の検証に必要なファイルがありません。"),
    "无法读取发布签名或版本文件，请检查挂载权限": ("Cannot read the signature or release files. Check volume permissions.", "リリース署名またはバージョンファイルを読み取れません。マウント先の権限を確認してください。"),
    "请检查 MS_RELEASE_PUBLIC 和 release.sig 的格式": ("Check the format of MS_RELEASE_PUBLIC and release.sig.", "MS_RELEASE_PUBLIC と release.sig の形式を確認してください。"),
    "采集进程需要 Linux 环境": ("The collector requires Linux.", "収集プロセスには Linux 環境が必要です。"),
    "滚动预算耗尽": ("Rolling request budget exhausted", "直近の集計期間のリクエスト上限に達しました。"),
    "磁盘空间不足": ("Low disk space", "ディスクの空き容量が不足しています。"),
    "批次或版本变化": ("Batch or version changed", "バッチまたはバージョンが変更されました。"),
    "时钟阶跃": ("Clock jump detected", "システム時刻の急変を検出しました。"),
    "中断请求尚未核查": ("Interrupted requests await review", "中断されたリクエストが未確認です。"),
    "管理员登录": ("Administrator signed in", "管理者のログイン"),
    "提交研究": ("Research job submitted", "分析ジョブの送信"),
    "环境配置请求启动采集": ("Collection requested by environment settings", "環境設定に基づく収集開始要求"),
    "环境配置停止采集": ("Collection stopped by environment settings", "環境設定に基づく収集停止"),
    "表单编号无效，请重新打开系统管理页面。": ("Invalid form ID. Reopen System administration and try again.", "フォームIDが無効です。システム管理画面を開き直してください。"),
    "通知设置未保存。日报时间须为 0 到 23 的整数。": ("Settings not saved. The report hour must be an integer from 0 to 23.", "通知設定を保存できませんでした。配信時刻には0～23の整数を入力してください。"),
    "未识别操作，请重新打开页面并点击对应按钮。": ("Unknown action. Reopen the page and select an action.", "操作を認識できません。ページを開き直し、該当するボタンを押してください。"),
    "请填写管理员密码和新的动态码。": ("Enter the administrator password and a new one-time code.", "管理者パスワードと新しいワンタイムコードを入力してください。"),
    "身份复核失败，请检查管理员密码并使用新的动态码。": ("Verification failed. Check the password and use a fresh one-time code.", "再認証に失敗しました。管理者パスワードを確認し、新しいワンタイムコードを使用してください。"),
    "通知设置已保存。": ("Notification settings saved.", "通知設定を保存しました。"),
    "已提交启动请求，等待采集进程预检。": ("Start requested. Waiting for collector preflight checks.", "開始を要求しました。収集プロセスの事前チェックを待っています。"),
    "已停止采集。": ("Collection stopped.", "収集を停止しました。"),
    "每格张数须大于 0 且不超过 100000，最多 10 位小数。": ("Contracts per grid must be greater than 0 and at most 100000, with up to 10 decimal places.", "グリッドごとの枚数には、0より大きく100000以下の数値を小数点以下10桁以内で入力してください。"),
    "研究任务已更新": ("Research job updated.", "分析ジョブを更新しました。"),
    "研究参数无效": ("Invalid research parameters.", "分析パラメーターが無効です。"),
    "无法计算双边赛跑，请检查对照警戒价及数据。": ("Cannot compare thresholds. Check the second threshold and the data.", "上下の価格への到達順を計算できません。比較用のアラート価格とデータを確認してください。"),
    "无法计算。请检查区间、合约参数、数据新鲜度及连续样本量。": ("Calculation failed. Check the range, contract settings, data freshness and number of consecutive samples.", "計算できません。価格範囲、契約仕様、データの鮮度、連続する標本数を確認してください。"),
    "双边赛跑要求两个目标价分别位于现价上方和下方": ("Set one target above the current price and the other below it.", "2つの目標価格は、現在値の上側と下側に1つずつ設定してください。"),
    "偏强": ("Bullish", "強気"),
    "偏弱": ("Bearish", "弱気"),
    "中性": ("Neutral", "方向感なし"),
    "区间震荡": ("Range-bound", "レンジ相場"),
    "趋势行情": ("Trending", "トレンド相場"),
    "异常冲击": ("Abnormal shock", "異常な価格変動"),
    "冲击过渡": ("Post-shock transition", "ショック後の移行局面"),
    "样本不足": ("Insufficient data", "標本不足"),
    "状态未定": ("Undetermined", "局面未確定"),
    "最新成交": ("Last trade", "直近の約定価格"),
    "标记价格": ("Mark price", "マーク価格"),
    "持仓量 · 张": ("Open interest · contracts", "未決済建玉（枚）"),
    "预测费率": ("Estimated funding rate", "予想資金調達率"),
    "结算费率": ("Settled funding rate", "確定資金調達率"),
    "低位区间": ("Low", "安値圏"),
    "中位区间": ("Middle", "中間圏"),
    "高位区间": ("High", "高値圏"),
    "未覆盖": ("Outside coverage", "対象期間外"),
    "紧急": ("Critical", "緊急"),
    "警告": ("Warning", "警告"),
    "提醒": ("Reminder", "お知らせ"),
    "系统": ("System", "システム"),
    "报告": ("Report", "レポート"),
    "恢复": ("Recovered", "復旧"),
    "短时下跌": ("Sudden drop", "短時間の下落"),
    "异常波动": ("Unusual volatility", "異常な値動き"),
    "资金费率拥挤": ("Crowded funding", "資金調達率の過熱"),
    "成交价偏离标记价": ("Trade and mark price divergence", "約定価格とマーク価格の乖離"),
    "压缩突破": ("Volatility breakout", "値幅収縮後のブレイクアウト"),
    "流动性扫盘": ("Liquidity sweep", "流動性スイープ"),
    "行情中断": ("Market data interrupted", "相場データの中断"),
    "采集预检异常": ("Collector preflight failed", "収集開始前のチェックで異常を検出"),
    "价格触达": ("Target reached", "目標価格に到達"),
    "市场状态突变": ("Sudden regime change", "市場局面の急変"),
    "归档剩余空间不足": ("Low archive space", "アーカイブ領域の空き容量不足"),
    "磁盘检查": ("Disk check", "ディスクの確認"),
    "数据超时": ("Stale data", "データ更新の遅延"),
    "新报价已收到": ("New quote received", "新しい価格を受信しました"),
    "网格路径回测": ("Grid path backtest", "グリッドの価格経路別バックテスト"),
    "滚动历史模型评分": ("Rolling historical model score", "ローリング方式による過去のモデル評価"),
    "宏观周期研究": ("Macro cycle analysis", "マクロ経済サイクルの分析"),
    "逆趋势事件回放": ("Countertrend event replay", "逆張りイベントの再現"),
    "先高后低": ("High first", "高値先行"),
    "先低后高": ("Low first", "安値先行"),
    "状态": ("Status", "ステータス"),
    "模拟完成": ("Simulation complete", "シミュレーション完了"),
    "资金费不完整，仅供敏感性分析": ("Incomplete funding data. Sensitivity analysis only.", "資金調達料のデータが不完全なため、感応度分析にのみ使用してください。"),
    "触发强平边界": ("Liquidation threshold reached", "強制決済ラインに到達"),
    "保证金不足，暂停": ("Paused due to insufficient margin", "証拠金不足のため一時停止"),
    "标记价未完整对齐": ("Mark prices are not fully aligned.", "マーク価格の時刻がすべて一致していません。"),
    "网格参数无效": ("Invalid grid parameters.", "グリッドの設定が無効です。"),
    "格距小于最小价格变动": ("Grid spacing is below the minimum price increment.", "グリッド間隔が最小価格変動幅を下回っています。"),
    "期末权益": ("Ending equity", "期末純資産額"),
    "已实现": ("Realized P&L", "実現損益"),
    "最大回撤百分比": ("Maximum drawdown (%)", "最大ドローダウン（%）"),
    "手续费": ("Fees", "取引手数料"),
    "资金费": ("Funding fees", "資金調達料"),
    "成交次数": ("Fills", "約定回数"),
    "期末张数": ("Ending contracts", "期末建玉枚数"),
    "样本数": ("Sample count", "標本数"),
    "截至": ("As of", "基準時刻"),
    "期限": ("Horizon", "対象期間"),
    "24 小时": ("24 hours", "24時間"),
    "有效窗口": ("Valid windows", "有効な期間数"),
    "弃权次数": ("Abstentions", "予測見送り回数"),
    "基准Brier": ("Baseline Brier score", "基準ブライアスコア"),
    "相对基准技能": ("Skill vs. baseline", "基準に対するスキルスコア"),
    "区间覆盖率": ("Interval coverage", "予測区間の被覆率"),
    "上行假设": ("Upside case", "上昇シナリオ"),
    "下行假设": ("Downside case", "下落シナリオ"),
    "确认次数": ("Confirmations", "確認回数"),
    "盘中触及": ("Intrabar hits", "足の途中での到達"),
    "当前阶段": ("Current phase", "現在の段階"),
    "样本": ("Sample", "標本"),
    "美国十年期国债收益率，MCSRE 单边去趋势": ("10Y US Treasury yield, one-sided MCSRE detrending", "米国10年債利回り（MCSREによる片側トレンド除去）"),
    "观测日期": ("Observation date", "観測日"),
    "收益率百分比": ("Yield (%)", "利回り（%）"),
    "趋势偏差": ("Trend deviation", "トレンドからの乖離"),
    "连续样本不足": ("Insufficient consecutive samples", "連続した標本が不足しています。"),
    "收益率样本不足": ("Insufficient yield observations", "利回りの標本が不足しています。"),
    "任务取消": ("Job cancelled", "ジョブを取り消しました。"),
    "00 经济与金融危机比较案例库": ("00 Comparative economic and financial crises", "00 経済・金融危機の比較事例集"),
    "01 资本论 政治经济学框架": ("01 Capital and political economy", "01 『資本論』と政治経済学の枠組み"),
    "02 经济学基础 微观与宏观框架": ("02 Microeconomics and macroeconomics", "02 経済学の基礎：ミクロとマクロ"),
    "03 时空流动性与宏观周期索引": ("03 Liquidity and macro cycles", "03 時空間における流動性とマクロサイクル"),
    "04 通胀与通缩的社会经济传导机制": ("04 How inflation and deflation spread", "04 インフレとデフレが社会経済に波及する仕組み"),
    "05 超级强势股与康波周期研究": ("05 High-momentum stocks and Kondratiev waves", "05 高モメンタム銘柄とコンドラチェフの波"),
    "06 地缘政治经济学 海权陆权与边缘地带": ("06 Geopolitics, sea power, land power and the Rimland", "06 地政経済学：海洋勢力・大陸勢力とリムランド"),
    "07 金融市场极端事件与制度失效案例库": ("07 Extreme market events and institutional failures", "07 金融市場の極端な事象と制度不全の事例集"),
    "08 国际汇率制度与货币保卫战专题": ("08 Exchange rate regimes and currency defense", "08 国際為替制度と通貨防衛"),
    "09 黑天鹅 流动性踩踏与市场微观结构专题": ("09 Black swans, liquidity shocks and market microstructure", "09 ブラックスワン、流動性危機と市場のミクロ構造"),
    "封条及清单已核验": ("Seal and manifest verified", "封印とマニフェストを検証済み"),
    "清单已核验": ("Manifest verified", "マニフェストを検証済み"),
    "无原子封条": ("No atomic seal", "アトミックな封印なし"),
    "主机校时记录不可用": ("Host clock synchronization record unavailable", "ホストの時刻同期記録を取得できません"),
    "主机校时记录过期或时钟阶跃": ("Host clock synchronization record expired or clock jump detected", "時刻同期記録の期限切れまたは時刻の急変"),
    "主机时钟未同步": ("Host clock not synchronized", "ホストの時刻が同期されていません"),
    "时钟偏差超限": ("Clock offset exceeds the limit", "時刻のずれが許容範囲を超えています"),
    "暂无数据": ("No data", "データなし"),
    "数据过期": ("Stale data", "データが古くなっています"),
    "类型": ("Type", "種類"),
    "品种": ("Asset", "銘柄"),
    "数据": ("Data", "データ"),
    "原因": ("Reason", "理由"),
    "假设": ("Assumptions", "前提条件"),
    "备注": ("Notes", "注記"),
    "历史研究库": ("Historical archive", "長期研究データ"),
    "回放，未经前瞻认证": ("Replay without forward validation", "過去データの再生、フォワード検証未実施"),
    "1 小时研究尺度，偏离 0.5%，不与旧版 15 分钟评分合并": ("Hourly analysis with a 0.5% deviation. Results are separate from the legacy 15-minute scores.", "1時間足で乖離率0.5%を使用。旧版の15分足の評価とは合算しません。"),
    "只按观测日期描述，未认证首次发布时间": ("Based on observation dates only. Initial publication times have not been verified.", "観測日基準の記述です。初回公表時刻は未検証です。"),
    "每格张数": ("Contracts per grid", "グリッドごとの枚数"),
    "权益抽样": ("Equity samples", "純資産額の標本"),
    "滑点": ("Slippage", "スリッページ"),
    "资金费缺失次数": ("Missing funding payments", "資金調達料の欠損回数"),
    "路径顺序": ("Price path order", "価格変動の順序"),
    "未知，两个同步标记价路径仅作情景估计": ("Unknown. The two synchronized mark price paths are scenario estimates only.", "順序は不明です。同期した2つのマーク価格経路はシナリオ推定用です。"),
    "六档多头网格，按小数张模拟，单次最多成交每格的 50%，不按交易所最小张数取整。滑点 5 bps，其余合约参数采用 1.0 快照。缺失资金费按零做敏感性分析。": ("Six-level long grid with fractional contracts. Each fill is capped at 50% of the grid quantity without rounding to the exchange minimum. Slippage is 5 bps. Other contract parameters use the v1.0 snapshot. Missing funding payments are treated as zero for sensitivity analysis.", "6段のロンググリッド。小数枚で計算し、1回の約定上限は各グリッドの50%です。取引所の最小注文単位への丸めは行いません。スリッページは5 bps、その他はバージョン1.0の契約仕様を使用します。感応度分析では欠損した資金調達料をゼロとします。"),
    "每格张数须大于 0 且不超过 100000": ("Contracts per grid must be greater than 0 and at most 100000.", "グリッドごとの枚数は0より大きく100000以下にしてください。"),
    "账本不平": ("Ledger out of balance", "帳簿の残高が一致しません"),
    "周期无效": ("Invalid interval", "時間足が無効です"),
    "未知品种": ("Unknown asset", "不明な銘柄"),
    "数据源无效": ("Invalid data source", "データソースが無効です"),
    "参数超出范围": ("Parameter out of range", "パラメーターが範囲外です"),
    "连续小时线不足，暂不可估算": ("Insufficient consecutive hourly candles for an estimate.", "連続した1時間足が不足しているため推定できません。"),
    "数据已过期，暂停实时估算": ("Stale data. Live estimates are paused.", "データが古いためリアルタイム推定を一時停止しました。"),
    "价格或期限超出范围": ("Price or horizon out of range.", "価格または期間が範囲外です。"),
    "参考价应位于网格区间内": ("The reference price must be inside the grid range.", "基準価格をグリッドの範囲内に設定してください。"),
    "REAL_MARKET": ("Confirmed market move", "実勢価格"),
    "SINGLE_RAIL_ANOMALY": ("Single-feed anomaly", "単一系列の異常"),
    "DATA_FAULT": ("Data error", "データ異常"),
    "CLEAR": ("No events in the window", "該当イベントなし"),
    "HORIZON_EVENT": ("Macro event in horizon", "期間内に重要指標あり"),
    "LIVE_EVENT_WINDOW": ("Event in progress", "イベント進行中"),
    "PRE_EVENT_CAUTION": ("Pre-event caution", "イベント前の警戒期間"),
    "POST_EVENT_COOLDOWN": ("Post-event cooldown", "イベント後の様子見期間"),
    "DISABLED": ("Disabled", "無効"),
    "CRASH_10PCT_24H": ("10% move in 24 hours", "24時間で10%変動"),
    "FLASH_WICK_15PCT": ("15% flash spike", "瞬間的な15%の変動"),
    "EXTREME_20PCT_HIGH_FUNDING_48H": ("20% move in 48 hours with high funding", "48時間で20%変動・高い資金調達率"),
    "DOWN": ("Down", "下落"),
    "UP": ("Up", "上昇"),
    "QUIET": ("Quiet", "平常"),
    "ACTIVE": ("Active", "進行中"),
    "PENDING": ("Pending", "確認待ち"),
    "save": ("Save settings", "設定の保存"),
    "start": ("Start collection", "収集開始"),
    "stop": ("Stop collection", "収集停止"),
    "SHORT_DROP": ("Sudden drop", "短時間の下落"),
    "HIGH_VOLATILITY": ("Unusual volatility", "異常な値動き"),
    "FUNDING_CROWDING": ("Crowded funding", "資金調達率の過熱"),
    "BASIS_DISLOCATION": ("Trade and mark price divergence", "約定価格とマーク価格の乖離"),
    "DEAD_WATER_BREAKOUT": ("Volatility breakout", "値幅収縮後のブレイクアウト"),
    "LIQUIDITY_SWEEP_TRAP": ("Liquidity sweep", "流動性スイープ"),
    "美联储利率决议": ("Federal Reserve interest rate decision", "米連邦公開市場委員会（FOMC）政策金利発表"),
    "美国非农就业数据": ("US nonfarm payrolls", "米非農業部門雇用者数"),
    "美国消费者价格指数": ("US Consumer Price Index", "米消費者物価指数"),
    "期权到期": ("Options expiry", "オプション満期"),
    "欧美假期薄盘窗口": ("US/EU holiday thin liquidity", "欧米休場・薄商い期間"),
    "季末/年末收盘窗口": ("Quarter/year-end close window", "四半期・年末クローズ期間"),
    "合约到期": ("Contract expiry", "先物の満期"),
    "before": ("Before", "変更前"),
    "after": ("After", "変更後"),
    "levels": ("Alert levels", "通知レベル"),
    "target_BTC": ("BTC target price", "BTCの目標価格"),
    "target_ETH": ("ETH target price", "ETHの目標価格"),
    "report_hour": ("Report hour", "配信時刻"),
    "kind": ("Job type", "種類"),
    "grid": ("Grid backtest", "グリッド"),
    "score": ("Model scoring", "モデル評価"),
    "macro": ("Macro analysis", "マクロ分析"),
    "counter": ("Countertrend analysis", "逆張り分析"),
    "epoch": ("Configuration revision", "設定世代"),
    "凭证摘要不符": ("Evidence checksum mismatch", "収集証跡のチェックサムが一致しません"),
    "连续样本不足或过期": ("Insufficient or stale consecutive samples", "連続標本の不足または期限切れ"),
    "最近一次采集不合格": ("Latest collection failed validation", "直近の収集が検証に失敗しました"),
    "响应与行情库不一致": ("Response differs from stored market data", "応答と保存済みの相場データが一致しません"),
    "采集意图已变化": ("Collection request changed", "収集要求が変更されました"),
    "数值异常": ("Invalid numeric value", "数値異常"),
    "无有效数据": ("No valid data", "有効なデータがありません"),
    "未知实时品种": ("Unknown live instrument", "不明なリアルタイム銘柄"),
    "无闭合 K 线": ("No closed candles", "確定足がありません"),
    "品种不匹配": ("Instrument mismatch", "銘柄の不一致"),
    "报价时间不合格": ("Invalid quote timestamp", "価格の時刻が無効です"),
    "行情接口拒绝": ("Market data request rejected", "相場データの要求が拒否されました"),
    "K 线字段或时间重复": ("Duplicate candle fields or timestamps", "ローソク足の項目または時刻が重複しています"),
    "未到收盘时刻": ("Candle has not closed yet", "ローソク足がまだ確定していません"),
    "K 线异常": ("Invalid candle", "ローソク足の異常"),
    "许可变化": ("Permissions changed", "権限が変更されました"),
    "未配置 Linux 生产采集许可": ("Linux production collection is not enabled", "Linux 本番環境での収集が許可されていません"),
    "等待重试": ("Waiting to retry", "再試行待ち"),
    "路径": ("Price path", "価格経路"),
}

_EN = {text: pair[0] for text, pair in _VALUES.items()}
_JA = {text: pair[1] for text, pair in _VALUES.items()}

for asset in ("BTC", "ETH"):
    error = f"通知设置未保存。{asset} 目标价须在 0 到 100000000 之间，最多 10 位小数。"
    _EN[error] = (
        f"Settings not saved. The {asset} target must be between 0 and 100000000 "
        "with at most 10 decimal places."
    )
    _JA[error] = (
        f"通知設定を保存できませんでした。{asset}の目標価格には0～100000000の数値を"
        "小数点以下10桁以内で入力してください。"
    )

_PREFIXES = {
    "未启动采集。Web 缺少配置 ": {
        "en": "Collection did not start. Missing web settings: ",
        "ja": "収集を開始できませんでした。Web 側で不足している設定：",
    },
    "采集进程缺少配置 ": {
        "en": "Missing collector settings: ",
        "ja": "収集プロセスで不足している設定：",
    },
}


_CATALOGS = {"en": _EN, "ja": _JA, HANT: zh_hant.VALUES}
_ZH_WINDOWS = {
    "CLEAR": "窗口内无宏观事件",
    "HORIZON_EVENT": "窗口内含宏观事件",
    "LIVE_EVENT_WINDOW": "宏观事件进行中",
    "PRE_EVENT_CAUTION": "事件前警戒期",
    "POST_EVENT_COOLDOWN": "事件后冷却期",
    "DISABLED": "已停用",
}


def _translate(text, lang):
    catalog = _CATALOGS[lang]
    if text in catalog:
        return catalog[text]
    for prefix, labels in _PREFIXES.items():
        if text.startswith(prefix):
            flags = text.removeprefix(prefix)
            label = zh_hant.NOTICE[prefix] if lang == HANT else labels[lang]
            return label + (flags.replace("、", ", ") if lang == "en" else flags)
    return text


@register.filter
def ui(value, lang):
    """Translate display values without changing the underlying service data."""
    if lang == "zh" and isinstance(value, str):
        return _ZH_WINDOWS.get(value, value)
    if lang not in _CATALOGS or value is None:
        return value
    text = str(value)
    # A single label can contain the same separator as a composite event.
    translated = _translate(text, lang)
    if translated != text or " · " not in text:
        return translated
    return " · ".join(_translate(part, lang) for part in text.split(" · "))


def _display_record(value, lang):
    if isinstance(value, dict):
        return {ui(k, lang): _display_record(v, lang) for k, v in value.items()}
    if isinstance(value, list):
        return [_display_record(item, lang) for item in value]
    return ui(value, lang) if isinstance(value, str) else value


@register.filter
def record_json(value, lang):
    """Translate the display copy only. Keep numbers and booleans as JSON values."""
    if lang in _CATALOGS:
        value = _display_record(value, lang)
    return json.dumps(value, indent=2, ensure_ascii=False)


@register.filter
def audit_detail(value, lang):
    if lang in _CATALOGS:
        return json.dumps(_display_record(value, lang), ensure_ascii=False)
    return value


# Delivery records contain formatted messages. Only translate known phrases,
# keeping the original prices, timestamps, event IDs and stored messages intact.
_NOTICE_LABELS = {
    "市场摘要": ("Market summary", "市場サマリー"),
    "北京时间": ("UTC+8", "UTC+8"),
    "暂无可用数据": ("No data available", "利用できるデータがありません"),
    "实时采集": ("Live collection", "リアルタイム収集"),
    "采集已停": ("Collection stopped", "収集停止中"),
    "历史研究": ("Historical research", "過去データの分析"),
    "小时收盘": ("Hourly close", "1時間足終値"),
    "，暂停实时分析": (", live analysis paused", "、リアルタイム分析を一時停止"),
    "24 根高低": ("High/low over the last 24 candles", "直近24本の高値・安値"),
    "采集": ("Collector", "収集"),
    "最近心跳": ("Last heartbeat", "最終ハートビート"),
    "活动告警": ("Active alerts", "発生中のアラート"),
    "交易禁用": ("Trading disabled", "売買禁止"),
    "暂无": ("None yet", "記録なし"),
    " 将于 ": (" scheduled for ", " 発表予定日時："),
    " 公布": ("", ""),
    "【": ("[", "【"),
    "】": ("] ", "】"),
}
_NOTICE = {
    lang: {
        **{k: v for k, v in catalog.items() if re.search(r"[\u4e00-\u9fff]", k)},
        **{prefix: labels[lang] for prefix, labels in _PREFIXES.items()},
        **{text: pair[index] for text, pair in _NOTICE_LABELS.items()},
    }
    for index, (lang, catalog) in enumerate((("en", _EN), ("ja", _JA)))
}
_NOTICE[HANT] = {**zh_hant.VALUES, **zh_hant.NOTICE}
_NOTICE_PART = re.compile("|".join(map(re.escape, sorted(_NOTICE["en"], key=len, reverse=True))))


@register.filter
def notice_text(value, lang):
    value = value.replace("北京时间", "UTC+8")
    catalog = _NOTICE.get(lang)
    if not catalog:
        return value
    return _NOTICE_PART.sub(lambda match: catalog[match[0]], value)
