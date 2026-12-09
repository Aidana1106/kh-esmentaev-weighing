"""Дашборд проекта (ЛЗ 14).

Запуск:
    pip install streamlit pandas requests
    streamlit run scripts/dashboard/app.py

Данные:
    - задачи и PR – GitHub API (репозиторий публичный, токен не нужен;
      при лимите запросов можно задать GH_TOKEN в переменной окружения);
    - DORA – docs/dora/metrics.csv (скрипт scripts/dora.py);
    - риски, зависимости, вехи, бюджет – из отчётов ЛЗ 5, 7, 8 (файл plan.py).
Часы по факту в проекте не учитывались, поэтому на панели бюджета их нет.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

import plan

ROOT = Path(__file__).resolve().parents[2]
REPO = "Aidana1106/kh-esmentaev-weighing"
TODAY = date.fromisoformat(os.environ.get("REPORT_DATE", date.today().isoformat()))

st.set_page_config(page_title="Весовая КХ «Есментаев» – дашборд", layout="wide")


@st.cache_data(ttl=600)
def issues() -> pd.DataFrame:
    h = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GH_TOKEN"):
        h["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    rows, page = [], 1
    while True:
        r = requests.get(f"https://api.github.com/repos/{REPO}/issues",
                         params={"state": "all", "per_page": 100, "page": page}, headers=h, timeout=30)
        r.raise_for_status()
        chunk = r.json()
        rows += chunk
        if len(chunk) < 100:
            break
        page += 1
    df = pd.DataFrame([{
        "№": i["number"], "Название": i["title"], "Тип": "PR" if "pull_request" in i else "Задача",
        "Состояние": i["state"], "Метки": ", ".join(l["name"] for l in i["labels"]),
        "Создана": pd.Timestamp(i["created_at"]).date(),
        "Закрыта": pd.Timestamp(i["closed_at"]).date() if i["closed_at"] else None,
    } for i in rows])
    return df


def week(d: date) -> date:
    return d - timedelta(days=d.weekday())


st.title("Весовая КХ «Есментаев» – дашборд проекта")
st.caption(f"Состояние на {TODAY:%d.%m.%Y}. Данные: GitHub API, docs/dora/metrics.csv, отчёты ЛЗ 5, 7, 8.")

sponsor, team = st.tabs(["Спонсору и заказчику", "Команде"])

with sponsor:
    st.subheader("Вехи (ЛЗ 5)")
    st.dataframe(pd.DataFrame(plan.MILESTONES), hide_index=True, use_container_width=True)

    if True:
        st.subheader("Внешние зависимости (ЛЗ 5)")
        dep = pd.DataFrame(plan.DEPENDENCIES)
        dep["Просрочено, дн."] = [max(0, (TODAY - date.fromisoformat(d)).days) if s != "выполнена" else 0
                                  for d, s in zip(dep["Срок"], dep["Статус"])]
        st.dataframe(dep, hide_index=True, use_container_width=True)
    if True:
        st.subheader("Топ-5 рисков (ЛЗ 7)")
        st.dataframe(pd.DataFrame(plan.RISKS), hide_index=True, use_container_width=True)

    st.subheader("Бюджет: деньги план / факт (ЛЗ 8)")
    b1, b2, b3 = st.columns(3)
    b1.metric("Реальные деньги по плану", f"{plan.BUDGET_PLAN_MONEY:,} ₸".replace(",", " "))
    b2.metric("Потрачено", f"{plan.BUDGET_FACT_MONEY:,} ₸".replace(",", " "),
              help="Хостинг – бесплатный тариф Oracle Cloud; платных сервисов не подключали")
    b3.metric("Риск-резерв (EMV топ-10)", "182 250 ₸ ≈ 36 чел.-дн.",
              help="Расход резерва не учитывался: часы по факту не записывали")
    st.caption("Часы по факту не учитывались – план 314 ч сравнить не с чем. Это урок для следующего проекта (ЛЗ 15).")

with team:
    df = issues()
    tasks = df[df["Тип"] == "Задача"]
    st.subheader("Поток: закрытые задачи по неделям")
    closed = tasks.dropna(subset=["Закрыта"]).copy()
    closed["Неделя"] = closed["Закрыта"].map(week)
    tp = closed.groupby("Неделя").size().rename("Закрыто задач")
    full = pd.Series(0, index=pd.date_range(min(tp.index), week(TODAY), freq="7D").date, name="Закрыто задач")
    full.update(tp)
    full.index = [d.strftime("%d.%m") for d in full.index]
    st.bar_chart(full, sort=False, x_label="Неделя (понедельник)", y_label="Закрыто задач")
    k1, k2, k3 = st.columns(3)
    k1.metric("Задач всего", len(tasks))
    k2.metric("Открыто", int((tasks["Состояние"] == "open").sum()))
    k3.metric("Throughput, задач в неделю (среднее)", f"{full.mean():.2f}".replace(".", ","))

    st.subheader("Время цикла и WIP")
    lt = (pd.to_datetime(closed["Закрыта"]) - pd.to_datetime(closed["Создана"])).dt.days
    board = pd.read_csv(ROOT / "docs/labs/ЛЗ 09. Выгрузка доски.csv", encoding="utf-8-sig",
                        parse_dates=["Взята в работу", "Готово"])
    b = board.dropna(subset=["Взята в работу", "Готово"])
    ct = (b["Готово"] - b["Взята в работу"]).dt.days
    days = pd.date_range(b["Взята в работу"].min(), b["Готово"].max())
    wip = [((b["Взята в работу"] <= d) & (b["Готово"] > d)).sum() for d in days]
    f1, f2, f3, f4 = st.columns(4)
    f1.metric("Время выполнения, среднее", f"{lt.mean():.1f}".replace(".", ",") + " дн.", help="от создания задачи до закрытия, GitHub")
    f2.metric("Время выполнения, p85", f"{lt.quantile(.85):.1f}".replace(".", ",") + " дн.")
    f3.metric("Время цикла, среднее / p85", f"{ct.mean():.1f} / {ct.quantile(.85):.1f}".replace(".", ",") + " дн.",
              help=f"от «взята в работу» до «готово», {len(b)} задач спринтов 1–2 (выгрузка доски ЛЗ 9)")
    f4.metric("Средний WIP", f"{sum(wip) / len(wip):.1f}".replace(".", ","), help="спринты 1–2, выгрузка доски ЛЗ 9")
    st.caption("Даты «взята в работу» вели только в спринтах 1–2 (до 03.11), поэтому время цикла и WIP – по ним.")

    st.subheader("DORA (scripts/dora.py)")
    s = pd.read_csv(ROOT / "docs/dora/summary.csv", encoding="utf-8-sig").set_index("Метрика")["Значение"]
    m = pd.read_csv(ROOT / "docs/dora/metrics.csv", encoding="utf-8-sig")
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Развёртываний в неделю", f"{s['Частота развёртываний, в неделю (среднее)']:.2f}".replace(".", ","),
              help=f"медиана {s['Частота развёртываний, в неделю (медиана)']:g}".replace(".", ","))
    d2.metric("Время до стенда, медиана", f"{s['Время от коммита до стенда, медиана, мин']:.0f} мин")
    d3.metric("Доля неудачных изменений", f"{s['Доля неудачных изменений, %']:.0f} %",
              help=f"{int(m['failed'].sum())} из {len(m)} изменений main")
    d4.metric("Время восстановления", f"{s['Время восстановления, медиана, мин']:.0f} мин", help="INC-1, docs/incidents.md")

    st.subheader("Открытые задачи и дефекты")
    st.dataframe(tasks[tasks["Состояние"] == "open"][["№", "Название", "Метки", "Создана"]],
                 hide_index=True, use_container_width=True)
