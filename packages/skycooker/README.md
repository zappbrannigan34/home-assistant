# SkyCooker (`skycooker`) — Мультиварка Redmond RMC-M92S

## Назначение / Overview

Пакет объединяет:
1. Уведомления в Telegram о событиях мультиварки **Redmond SkyCooker RMC-M92S** (`MAC CE:5D:75:2D:54:91`, прошивка `1.5`, подключена через `WT32-ETH01 Bluetooth Proxy` на интеграции `kai-zer-ru/skycooker-ha` v1.3.5) через общий диспетчер `packages/notifications`:
   - завершение готовки (`p3_info`);
   - ожидание загрузки продуктов, например после закипания в режиме «Паста/Макароны» (`p3_info`);
   - ошибка устройства или остановка из-за потери питания (`p1_urgent`, с автосбросом при возврате в норму);
   - потеря BLE-связи более 2 часов (`p2_maintenance`, с автосбросом при восстановлении).
2. Скрипты `script.skycooker_start_cooking` и `script.skycooker_stop_cooking` для безопасного старта/остановки из автоматизаций и Алисы.
3. Конфигурацию `yandex_smart_home` (`devices.types.cooking.multicooker`, `slow: true`) с пробросом в комнату **«Кухня»** под именем **«Мультиварка»**: включение/выключение, 18 программ готовки, целевая температура (`40–200 °C`, шаг `5 °C`), датчик текущей температуры и переключатель автоподогрева (`keep_warm`).
4. Отдельный YAML-дашборд [`dashboards/skycooker_dashboard.yaml`](../../dashboards/skycooker_dashboard.yaml) на базе Lovelace-карточки `kai-zer-ru/skycooker-ha-card` (`v1.4.1`, `/local/community/skycooker-ha-card/skycooker-ha-card.js`).

---

## Сущности / Key Entities

| Entity ID | Тип | Назначение |
|---|---|---|
| `script.skycooker_start_cooking` | `script` | Запуск выбранной программы (при «Режим ожидания» выбирает «Подогрев» и стартует) |
| `script.skycooker_stop_cooking` | `script` | Остановка готовки / автоподогрева (`button.skycooker_rmc_m92s_stop`) |
| `input_boolean.skycooker_error_warned` | `input_boolean` | Флаг дедупликации уведомлений об ошибке (без `initial:`) |
| `input_boolean.skycooker_offline_warned` | `input_boolean` | Флаг дедупликации уведомлений о потере BLE-связи (без `initial:`) |
| `automation.skycooker_cooking_finished` | `automation` | Telegram-уведомление при завершении готовки (`cooking_active: on → off`) |
| `automation.skycooker_wait_product_alert` | `automation` | Telegram-уведомление «Ожидание загрузки продуктов» |
| `automation.skycooker_error_alert` / `_clear` | `automation` | Срочное уведомление об ошибке / потере питания и автоочистка |
| `automation.skycooker_offline_watchdog` / `_clear` | `automation` | Сторож недоступности по BLE (`> 2 ч`) и автоочистка |
| `script.skycooker_cabbage_preset_stage1` | `script` | Безопасная предустановка Этапа 1 рецепта капусты (`Жарка`, 18 мин, автоподогрев выкл) без старта |
| `script.skycooker_cabbage_stage1_fry` | `script` | Этап 1 рецепта тушёной капусты (`Жарка`, 18 мин, крышка открыта) с пошаговыми подсказками в Telegram и на Станцию Мини (Кухня) |
| `script.skycooker_cabbage_stage2_stew` | `script` | Этап 2 рецепта (`Тушение`, 40 мин, автоподогрев вкл) с напоминаниями на 20-й и 34-й минуте + 10 мин настаивания |
| `script.skycooker_cabbage_evaporate` | `script` | Короткая «Жарка» 4 мин с открытой крышкой для выпаривания лишней влаги |
| `script.skycooker_cabbage_stop_all` | `script` | Полная остановка мультиварки и активных таймеров рецепта |
| `automation.skycooker_cabbage_cancel_timers_on_stop` | `automation` | Автоотмена таймеров рецепта при нажатии «Стоп» или вызове `skycooker.stop_cooking` |

---

## Зависимости на сервере (не в git)

- Интеграция `custom_components/skycooker` (`kai-zer-ru/skycooker-ha` v1.3.5), режим `persistent_connection: false`, `scan_interval: 30 с`.
- Ресурс Lovelace `/local/community/skycooker-ha-card/skycooker-ha-card.js` (`kai-zer-ru/skycooker-ha-card` v1.4.1) и регистрация дашборда `skycooker-control` в `/config/configuration.yaml`.

---

## Version

- **1.1.0** (`2026-12-02`) — добавлен пошаговый сценарий рецепта тушёной капусты с сосисками (`skycooker_cabbage_recipe.yaml`, подсказки в Telegram и на Станцию Мини кухня) и блок управления рецептом на дашборде `skycooker_dashboard.yaml`.
- **1.0.0** (`2026-12-02`) — первичная версия: уведомления через `packages/notifications`, скрипты запуска/остановки, конфигурация `yandex_smart_home` для 18 программ `RMC-M92S` и дашборд `skycooker_dashboard.yaml`.
