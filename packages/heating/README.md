# Heating Control Package (`zap`)

Управление двумя радиаторными термоголовками **Moes TV01-ZB** (`climate.radiator_back_zap` и `climate.radiator_left_zap`) в комнате `zap` от комнатного мультисенсора **Wirenboard** (`sensor.sensor_zap_temperature`) с целевой температурой по умолчанию **`25.0 °C`** и интерактивным Plotly-дашбордом [`dashboards/heating_dashboard.yaml`](../../dashboards/heating_dashboard.yaml).

---

## Архитектура

Решение разделено на два неконфликтующих слоя (строгий принцип **Single-Writer**):

1. **Контур терморегуляции — готовая интеграция [`Versatile Thermostat`](https://github.com/jmcollin78/versatile_thermostat) (`over_climate`, v12.1.1):**
   - Создаёт единый термостат комнаты `climate.heating_zap` с шагом `0.5 °C` и пресетом по умолчанию **`Comfort = 25.0 °C`** (`Eco = 22.0 °C`, `Boost = 26.5 °C`, `Frost = 15.0 °C`).
   - Источник температуры комнаты: `sensor.sensor_zap_temperature` (уличная температура: `sensor.yandex_pogoda_temperature`).
   - Управляемые устройства: `climate.radiator_back_zap` и `climate.radiator_left_zap`.
   - **Auto-regulation (`Strong`, `dtemp = 0.5 °C`, `period = 10 мин`, `auto_regulation_use_device_temp: false`, `sync_device_internal_temp: false`):** ПИ-регулятор плавно смещает уставку обеих головок в диапазоне `20..30 °C` (`±5 °C` от цели) строго по ошибке комнатного датчика `sensor.sensor_zap_temperature` без положительной обратной связи от горячей трубы и без частой записи калибровки в Zigbee (не чаще раза в 10 минут при сдвиге `>= 0.5 °C`).
   - **Auto-start/stop (`Medium`) + `repair_incorrect_state: true`:** при устойчивом перегреве комнаты выше уставки переводит обе головки в `hvac_mode: off` (включается аппаратный `heating_stop` / `HS` — клапаны закрыты на 100%, расход батареек 0) и автоматически возвращает их в `off` за ~3 с даже после перезагрузки/калибровки головки; при остывании комнаты к цели включает `heat`.
   - **Учёт окон:** использует `binary_sensor.heating_zap_window_open` (срабатывает только при открытии приводов Drivent `>= 25%`, не мешая фоновой приточной вентиляции по CO₂ на `2–24%`).

2. **Аппаратная обвязка, сенсоры графиков и сервисные скрипты — `packages/heating/heating_control.yaml` (v1.1.0):**
   - **Никогда** не изменяет `hvac_mode` и `temperature` физических головок напрямую (исключает гонки с `Versatile Thermostat`).
   - Trigger-based template сенсоры для исторических графиков Plotly и человекочитаемой диагностики:
     - `sensor.heating_zap_target_temperature` — историческая кривая целевой уставки (`°C`);
     - `sensor.heating_zap_temperature_error` — отклонение `T_комнаты − T_цели` (`°C`, `+` перегрев, `−` нужен нагрев);
     - `sensor.heating_zap_active_valves` — число открытых радиаторных клапанов (`0..2 шт`);
     - `sensor.heating_zap_status` — понятное текстовое описание режима контура без внутренних кодов.
   - Сервисные скрипты для кнопок дашборда:
     - `script.heating_zap_restore_comfort` — возврат `climate.heating_zap` к пресету `Comfort (25.0 °C)` без лишнего пробуждения спящих в `HS` клапанов;
     - `script.heating_zap_poll_radiators` — разовый ручной запрос свежей `local_temperature` у обеих термоголовок по Zigbee (`switch.*_online`).
   - `automation.heating_zap_device_enforcer`: пока головка в состоянии `heat`, удерживает `preset_mode: manual` (защита от сброса в заводское расписание `auto` после замены батареек), выключает встроенные `open_window` и `frost_protection` головки, держит `local_temperature_calibration = 0.0 °C` и нормализует резервные внутренние пресеты (`25 / 22 / 18 / 15 °C`). В состоянии `off` (`HS`) соблюдает полную радиотишину.
   - `automation.heating_zap_trv_poll`: раз в 30 минут запрашивает обновление `local_temperature` через `switch.radiator_*_online`, **только** если головка в `heat` и молчала `>= 25` минут.
   - `automation.heating_zap_valve_error_alert` / `heating_zap_valve_error_clear`: уведомление в Telegram через `script.notify_dispatch` (`p2_maintenance`), если `sensor.radiator_*_error_status > 0` (`F1`/`F2`/`F3`) держится дольше 2 минут.

---

## Сущности пакета и термостата

| Entity ID | Тип | Назначение |
|---|---|---|
| `climate.heating_zap` | Climate (VTherm) | Главный термостат комнаты `zap` (по умолчанию `25.0 °C`, от `sensor.sensor_zap_temperature`) |
| `sensor.heating_zap_target_temperature` | Template Sensor | Действующая целевая температура (`°C`) для графика и индикатора |
| `sensor.heating_zap_temperature_error` | Template Sensor | Отклонение `T_комнаты − T_цели` (`°C`) |
| `sensor.heating_zap_active_valves` | Template Sensor | Количество открытых клапанов радиаторов (`0..2 шт`) |
| `sensor.heating_zap_status` | Template Sensor | Человекочитаемый статус режима отопления |
| `binary_sensor.heating_zap_window_open` | Template Binary Sensor | Залповое открытие окон Drivent (`>= 25%`) |
| `script.heating_zap_restore_comfort` | Script | Кнопка быстрого возврата в пресет `Комфорт (25 °C)` |
| `script.heating_zap_poll_radiators` | Script | Кнопка ручного опроса температуры обеих батарей по Zigbee |
| `input_boolean.heating_zap_back_error_warned` | Input Boolean | Флаг отправленного алерта ошибки задней головки |
| `input_boolean.heating_zap_left_error_warned` | Input Boolean | Флаг отправленного алерта ошибки левой головки |
| `automation.heating_zap_device_enforcer` | Automation | Сторож `manual`, `calibration=0` и отключения встроенного `open_window` |
| `automation.heating_zap_trv_poll` | Automation | Щадящий 30-минутный опрос температуры активных головок |
| `automation.heating_zap_valve_error_alert` | Automation | Уведомление об ошибках привода `F1`/`F2`/`F3` |
| `automation.heating_zap_valve_error_clear` | Automation | Сброс уведомления после устранения ошибки привода |

---

## Дашборд (`Heating Control`)

Файл: [`dashboards/heating_dashboard.yaml`](../../dashboards/heating_dashboard.yaml)

Регистрация в `/config/configuration.yaml` (`lovelace.dashboards`):

```yaml
    heating-control:
      mode: yaml
      title: Heating Control
      icon: mdi:radiator
      show_in_sidebar: true
      filename: dashboards/heating_dashboard.yaml
```

Состав дашборда (по аналогии с `Humidity Control` и `Ventilation Control`):
- **Основной график Plotly (`560 px`):** симметричное масштабирование `y1` (`Температура °C`) и `y2` (`Отклонение °C`) вокруг текущей уставки, коридор `±0.5 °C`, кривые `Комната`, `Цель`, `Батарея задняя`, `Батарея левая`, `ПИ-уставка головок`, `Отклонение (°C)` и ступенчатая заливка `Открыто батарей (0–2)` в нижней части графика; быстрые диапазоны `1h / 6h / 12h / 24h / 3d / 7d`.
- **График внешних факторов (`240 px`):** уличная температура и процент открытия оконных приводов `Drivent`.
- **Боковая панель (`sidebar`):** карточка термостата `climate.heating_zap`, 4 стрелочных индикатора (`Комната`, `Цель`, `Батарея задняя`, `Батарея левая`), кнопки `Комфорт 25 °C` и `Опросить батареи`, настройка температур всех 4 пресетов и полная диагностика контура и обеих головок Moes TV01-ZB.

---

## Установка и деплой

1. Установить `custom_components/versatile_thermostat` (v12.1.1+) в `/config/custom_components/versatile_thermostat`.
2. Скопировать `packages/heating/` в `/config/packages/heating/` и `dashboards/heating_dashboard.yaml` в `/config/dashboards/heating_dashboard.yaml`.
3. Добавить запись `heating-control` в `/config/configuration.yaml` (`lovelace.dashboards`).
4. Проверить конфигурацию (`POST /api/config/core/check_config`) и выполнить **полный перезапуск** Home Assistant Core (`homeassistant.restart` обязателен при добавлении новых trigger-based `template:` сенсоров и регистрации нового YAML-дашборда в `configuration.yaml`).
