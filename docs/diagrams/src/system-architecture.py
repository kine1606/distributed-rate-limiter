"""Render the project architecture to a slide-ready PNG with Matplotlib."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from matplotlib.path import Path as DrawPath


WIDTH, HEIGHT = 1920, 1480
PAPER = "#f4f6fa"
WHITE = "#ffffff"
CARD = "#f9fbfd"
INK = "#16273c"
MUTED = "#3c4e62"
BORDER = "#d1dae5"
TEAL = "#086762"
INDIGO = "#4d4587"
AMBER = "#82500d"


def render(output: Path) -> None:
    fig = plt.figure(figsize=(WIDTH / 100, HEIGHT / 100), facecolor=PAPER)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set(xlim=(0, WIDTH), ylim=(HEIGHT, 0))
    ax.axis("off")

    def text(x, y, words, *, size=12, color=INK, bold=False, center=False):
        ax.text(
            x, y, words, fontsize=size, color=color, va="center",
            ha="center" if center else "left", weight="bold" if bold else "normal",
            fontfamily="DejaVu Sans", linespacing=1.40, zorder=6,
        )

    def panel(x, y, width, height, *, fill=WHITE, radius=18):
        ax.add_patch(FancyBboxPatch(
            (x, y), width, height, boxstyle=f"round,pad=0,rounding_size={radius}",
            facecolor=fill, edgecolor=BORDER, linewidth=1.05, zorder=1,
        ))

    def section(x, y, width, height, title, accent, *, compact=False):
        panel(x, y, width, height)
        heading_y = y + (31 if compact else 43)
        ax.plot(
            [x + 24, x + 24], [heading_y - 11, heading_y + 11],
            color=accent, linewidth=2.8, solid_capstyle="round", zorder=3,
        )
        text(x + 42, heading_y, title, size=14 if compact else 20, color=accent, bold=True)

    def card(x, y, width, height, title, detail):
        panel(x, y, width, height, fill=CARD, radius=12)
        text(x + 20, y + 26, title, size=14.5, bold=True)
        detail_y = y + (69 if "\n" in detail else 54)
        text(x + 20, detail_y, detail, size=11.5, color=MUTED)

    def arrow(points, *, color=TEAL, both=False, dashed=False):
        path = DrawPath(points, [DrawPath.MOVETO] + [DrawPath.LINETO] * (len(points) - 1))
        ax.add_patch(FancyArrowPatch(
            path=path, arrowstyle="<|-|>" if both else "-|>", color=color, linewidth=1.55,
            linestyle=(0, (4, 3)) if dashed else "solid", mutation_scale=12, zorder=4,
        ))

    def label(x, y, words, color, *, center=False):
        text(x, y, words, size=10.7, color=color, bold=True, center=center)

    # Entry points
    text(76, 76, "Distributed rate limiter", size=38, bold=True)
    text(80, 133, "Multi-tenant API checks, usage billing, and merchant management", size=16, color=MUTED)
    arrow([(1500, 77), (1556, 77)])
    text(1575, 77, "Calls and data access", size=11.3, color=MUTED)
    arrow([(1500, 115), (1556, 115)], color=INDIGO, dashed=True)
    text(1575, 115, "Asynchronous events", size=11.3, color=MUTED)

    section(76, 190, 1058, 170, "API traffic", TEAL, compact=True)
    section(1194, 190, 650, 170, "Merchant administration", INDIGO, compact=True)
    card(104, 254, 240, 78, "API client", "Calls the merchant API")
    card(445, 254, 280, 78, "Merchant gateway", "Requests a limit decision")
    card(825, 254, 281, 78, "Merchant backend", "Handles allowed calls")
    card(1222, 254, 250, 78, "Merchant operator", "Manages tenant settings")
    card(1565, 254, 250, 78, "Merchant portal", "Plans, usage, and invoices")
    arrow([(344, 302), (445, 302)])
    label(394, 277, "HTTPS", TEAL, center=True)
    arrow([(725, 302), (825, 302)])
    label(775, 277, "If allowed", TEAL, center=True)
    arrow([(1472, 302), (1565, 302)], color=INDIGO)

    # Main services
    section(76, 432, 1058, 488, "Data plane", TEAL)
    section(1194, 432, 650, 488, "Control plane", INDIGO)
    text(325, 478, "One C++20 instance of N", size=12.3, color=MUTED)
    text(1480, 478, "Python and FastAPI", size=12.3, color=MUTED)

    card(104, 511, 1002, 78, "gRPC service", "Resolves merchant keys, validates requests, and applies backpressure")
    arrow([(626, 332), (626, 511)], both=True)
    label(650, 385, "gRPC Check / CheckBatch", TEAL)
    text(650, 408, "Allow or deny, with reason and retry time", size=10.8, color=MUTED)
    arrow([(604, 589), (604, 619)])
    card(104, 619, 1002, 78, "CompositeCore", "Customer limits, merchant capacity, and Redis failure policy")

    card(104, 744, 454, 122, "Local decisions", "LeasedCore serves preallocated tokens\nPlan and deny caches, merchant key index")
    card(606, 744, 500, 122, "Redis-backed decisions", "Exact checks via StrictCore, plus lease refills\nTimeouts, retries, and circuit breakers")
    arrow([(604, 697), (604, 719), (330, 719), (330, 744)])
    arrow([(604, 697), (604, 719), (866, 719), (866, 744)])
    arrow([(558, 802), (606, 802)])
    text(365, 894, "Redis outage · Free denies. Paid may allow unverified checks.", size=10.3, color=MUTED)

    card(1222, 511, 593, 78, "FastAPI management service", "Plans, keys, top-ups, overrides, and audit history")
    arrow([(1690, 332), (1690, 511)], color=INDIGO, both=True)
    label(1714, 391, "REST", INDIGO)
    card(1222, 634, 273, 104, "Billing jobs", "Period close, invoices,\nand payment retries")
    card(1542, 634, 273, 104, "Alert notifier", "Receives quota alerts\nand retries delivery")
    card(1222, 816, 273, 78, "Payment sandbox", "Returns payment status")
    card(1542, 816, 273, 78, "Merchant webhook", "Receives usage alerts")
    arrow([(1347, 738), (1347, 816)], color=INDIGO, both=True)
    label(1370, 778, "Charge / result", INDIGO)
    arrow([(1678, 738), (1678, 816)], color=INDIGO, dashed=True)
    label(1701, 778, "Signed alert", INDIGO)

    # Shared Redis state and links
    section(76, 1064, 1768, 224, "Redis Cluster", AMBER)
    text(366, 1110, "Shared state, atomic Lua scripts, and Pub/Sub", size=12.3, color=MUTED)
    card(104, 1140, 541, 112, "Tenant data", "Keys, plans, counters, token buckets,\nbilling totals, and audit records")
    card(687, 1140, 541, 112, "Atomic quota and rate checks", "Redis TIME, request-ID deduplication,\noverages, and token lease refills")
    card(1270, 1140, 545, 112, "Pub/Sub events", "plan-changes refreshes plans and keys\nrl-alerts triggers merchant notifications")

    arrow([(330, 1064), (330, 866)], color=INDIGO, dashed=True)
    label(355, 979, "Plan and key changes", INDIGO)
    arrow([(866, 866), (866, 1064)], both=True)
    label(890, 979, "Lua checks and refills", TEAL)

    arrow([(1222, 549), (1164, 549), (1164, 1010), (1280, 1010), (1280, 1064)], color=INDIGO, both=True)
    label(1189, 978, "Plan writes and publish", INDIGO)
    arrow([(1596, 1064), (1596, 1010), (1519, 1010), (1519, 685), (1495, 685)], color=INDIGO, both=True)
    label(1544, 978, "Usage totals and invoices", INDIGO)
    arrow([(1844, 1180), (1880, 1180), (1880, 683), (1815, 683)], color=INDIGO, dashed=True)
    label(1787, 1007, "rl-alerts", INDIGO)
    card(104, 945, 210, 78, "Admin CLI", "rlctl writes to Redis")
    arrow([(209, 1023), (209, 1064)], color=INDIGO)

    panel(76, 1333, 1768, 96)
    text(103, 1381, "Observability", size=17, bold=True)
    text(382, 1369, "Prometheus", size=13.3, bold=True)
    text(382, 1397, "Scrapes /metrics from each limiter", size=11.7, color=MUTED)
    text(851, 1369, "Usage events", size=13.3, bold=True)
    text(851, 1397, "Optional JSONL for reconciliation", size=11.7, color=MUTED)
    text(1306, 1369, "Benchmark and demo dashboards", size=13.3, bold=True)
    text(1306, 1397, "Show performance results and live metrics", size=11.7, color=MUTED)

    fig.savefig(output, dpi=200, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    render(Path(__file__).resolve().parents[1] / "system-architecture.png")
