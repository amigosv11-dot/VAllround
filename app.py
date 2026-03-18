import streamlit as st
import pandas as pd

st.set_page_config(page_title="Дашборд Обмена: Bkash (BDT) -> RUB / USD", layout="wide")

st.title("💸 Калькулятор выгодного обмена: Bkash (BDT) -> RUB / USD")
st.markdown("Сравнение различных маршрутов обмена для максимизации прибыли.")

st.sidebar.header("Ввод данных")

amount_bdt = st.sidebar.number_input("Сумма для обмена (BDT)", min_value=100.0, value=10000.0, step=100.0)

st.sidebar.subheader("Прямые курсы")
rate_bdt_rub = st.sidebar.number_input("Курс BDT -> RUB (Сколько рублей за 1 BDT)", value=0.68, format="%.4f")
rate_usd_bdt = st.sidebar.number_input("Курс USD -> BDT (Сколько BDT за 1 USD)", value=123.0, format="%.2f")
rate_usd_rub = st.sidebar.number_input("Курс USD -> RUB (Сколько рублей за 1 USD)", value=90.0, format="%.2f")

st.sidebar.subheader("Криптовалютные курсы (P2P)")
rate_bdt_usdt = st.sidebar.number_input("Курс USDT -> BDT (Сколько BDT за 1 USDT на Bkash)", value=124.5, format="%.2f")
rate_usdt_rub = st.sidebar.number_input("Курс USDT -> RUB (Сколько рублей за 1 USDT)", value=92.5, format="%.2f")


# Расчеты маршрутов для получения RUB
st.header("📊 Маршруты обмена в Рубли (RUB)")

# Маршрут 1: Прямой обмен BDT -> RUB
route1_rub = amount_bdt * rate_bdt_rub

# Маршрут 2: BDT -> USD -> RUB
route2_usd = amount_bdt / rate_usd_bdt
route2_rub = route2_usd * rate_usd_rub

# Маршрут 3: BDT -> USDT -> RUB (через крипту)
route3_usdt = amount_bdt / rate_bdt_usdt
route3_rub = route3_usdt * rate_usdt_rub

# Создаем DataFrame для отображения результатов
results_data = {
    "Маршрут": [
        "1. Прямой обмен (BDT -> RUB)",
        "2. Через доллар (BDT -> USD -> RUB)",
        "3. Через крипту (BDT -> USDT -> RUB)"
    ],
    "Промежуточная валюта": [
        "-",
        f"{route2_usd:.2f} USD",
        f"{route3_usdt:.2f} USDT"
    ],
    "Итог в RUB": [
        route1_rub,
        route2_rub,
        route3_rub
    ]
}

df_results = pd.DataFrame(results_data)

# Сортируем по убыванию выгоды
df_results = df_results.sort_values(by="Итог в RUB", ascending=False).reset_index(drop=True)

# Форматируем колонку итога для красивого вывода
df_results_styled = df_results.copy()
df_results_styled["Итог в RUB"] = df_results_styled["Итог в RUB"].apply(lambda x: f"{x:,.2f} ₽")

st.table(df_results_styled)

# Выделяем лучший маршрут
best_route = df_results.iloc[0]
st.success(f"🏆 **Самый выгодный маршрут:** {best_route['Маршрут']} \n\n"
           f"💵 **Вы получите:** {best_route['Итог в RUB']:,.2f} ₽")


st.header("📈 Детализация потерь/выгоды относительно прямого обмена")
diff_route2 = route2_rub - route1_rub
diff_route3 = route3_rub - route1_rub

col1, col2 = st.columns(2)
with col1:
    st.metric(label="BDT -> USD -> RUB vs Прямой",
              value=f"{route2_rub:,.2f} ₽",
              delta=f"{diff_route2:,.2f} ₽")

with col2:
    st.metric(label="BDT -> USDT -> RUB vs Прямой",
              value=f"{route3_rub:,.2f} ₽",
              delta=f"{diff_route3:,.2f} ₽")

st.markdown("---")
st.markdown("💡 *Примечание: Учитывайте возможные комиссии переводов и P2P платформ (Binance, Bybit, Garantex и др.), которые могут не входить в чистый курс.*")
