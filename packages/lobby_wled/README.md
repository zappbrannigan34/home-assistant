# Lobby WLED & Wall Switch / Освещение прихожей (WLED + клавиши Aqara `switch-lobby`)

## Назначение

Пакет управляет светодиодным светильником в прихожей на базе контроллера `ESP8266MOD` (`WLED Lobby`, `192.168.88.157`, `120` LED `TM1814` RGBW) и разводит клавиши трёхклавишного выключателя Aqara D1 `switch-lobby` (`5842731e55a6073880a484018c635855`, режим `decoupled`) между верхним светом и светильником WLED:

1. **Левая клавиша `switch-lobby` (`single_left` → `automation.switch_lobby_left_single_light_lobby_toggle`)** — переключает **строго** верхний свет прихожей `light.wiz_tunable_white_a347d1` (`light_lobby`) через `light.toggle`: при включении `100%`, `4000 K` и переход **8 секунд**, при выключении — переход **3 секунды**. Исключает старый широковещательный `target: area_id: [lobby]` и дублирующиеся UI-правила (`1737309283997`, `1737579339242`, `1786878720475`), чтобы нажатие левой клавиши не затрагивало `light.wled_lobby`.
2. **Правая клавиша `switch-lobby` (`single_right` → `automation.switch_lobby_right_single_wled_lobby_toggle`)** — переключает светильник WLED `light.wled_lobby` через `script.lobby_wled_toggle`: плавное включение тёплого белого света `[255, 181, 110, 255]` (`Solid`, на последней яркости до выключения, переход **8 секунд**) и плавное выключение (**3 секунды**). Средняя клавиша (`single_center`) остаётся свободной.
3. **Плавное включение тёплого света из Алисы и UI HA (`automation.lobby_wled_warm_soft_on`)** — при любом обычном включении `light.wled_lobby` из состояния `off` (голосом через Алису «Алиса, включи светильник в прихожей», с указанием яркости или кнопкой в UI Home Assistant) без явного цвета/эффекта выводит ленту в эталонный тёплый белый оттенок `[255, 181, 110, 255]` (`effect: Solid`, гамма `2.8`) с плавным переходом **8 секунд**, **сохраняя ту яркость, которая была перед выключением** (либо выходя на явно запрошенную яркость). Если пользователь явно запросил конкретный цвет или сцену («Алиса, включи свечу / синий»), автоматизация не вмешивается.
4. **Плавное выключение (3 секунды)** — обеспечивается на аппаратном уровне контроллера WLED (`light.tr.mode: true`, `light.tr.dur: 30` = `3.0 с` на `42 FPS`) при любом вызове `light.turn_off`, а также явно задано в скрипте `script.lobby_wled_toggle`.
5. **Защита от проблем `ESP8266 + TM1814`** — используется кастомная прошивка `WLED v0.15.4` (`ESP8266_0154_SLIM`, `vid: 2612170`, `160 MHz`, `IRAM48`, без утечки `ERR_NORAM` ветки `16.0.x` и без runtime `ESP.restart()`), пресет загрузки `3` (`boot_warm_off`, `def.on: false`) исключает самопроизвольное включение после перебоев 220В, сущность `update.wled_lobby_firmware` добавлена в `update_exclusions` автообновления HA, а `light.wled_lobby` включён в `packages/power_recovery`.

## Устройства и сущности

| Параметр / Entity ID | Значение |
|---|---|
| Выключатель прихожей | Aqara D1 `QBKG26LM`, три клавиши (`decoupled`), Device ID `5842731e55a6073880a484018c635855` |
| Верхний свет (`single_left`) | `light.wiz_tunable_white_a347d1` (`light_lobby`, в УДЯ — **`Свет`** в **`Прихожая`**): `100%`, `4000 K`, вкл `8 с` / выкл `3 с` |
| Контроллер WLED (`single_right`) | `ESP8266MOD` (`4 MB` Flash, MAC `E8:DB:84:98:8C:D2`, статика `192.168.88.157`), `WLED 0.15.4` (`ESP8266_0154_SLIM`, `vid: 2612170`, `160 MHz`) |
| Лента | `2 × 60` LED `TM1814` RGBW параллельно (`len: 60`, `type: 31`, пин **RX** / `pin: [3]` I2S DMA — без блокировки старта загрузчика, `42 FPS`, `ref: true`, гамма `2.8`) |
| Светильник WLED | `light.wled_lobby` (в УДЯ — **`Светильник`** в **`Прихожая`**, `devices.types.light`): `[255, 181, 110, 255]`, `Solid`, вкл `8 с` / выкл `3 с` |
| Автоматизации | `automation.switch_lobby_left_single_light_lobby_toggle`, `automation.switch_lobby_right_single_wled_lobby_toggle`, `automation.lobby_wled_warm_soft_on` |
| Скрипт переключения | `script.lobby_wled_toggle` |

## Установка

1. Скопировать `packages/lobby_wled/lobby_wled_light.yaml` в `/config/packages/lobby_wled/lobby_wled_light.yaml`.
2. Удалить из серверного `/config/automations.yaml` только три устаревшие записи левой клавиши прихожей: `1737309283997`, `1737579339242`, `1786878720475`.
3. Проверить конфигурацию (`POST /api/config/core/check_config` → `valid`), выполнить `script.reload` и `automation.reload` и удалить осиротевшие записи этих трёх старых правил из `core.entity_registry` через WS `config/entity_registry/remove`.

## Version

- **1.1.1** (2026-12-26) — сохранение последней яркости до выключения в `automation.lobby_wled_warm_soft_on` и `script.lobby_wled_toggle` (убран принудительный сброс на `100%`).
- **1.1.0** (2026-12-26) — разделены клавиши `switch-lobby`: `single_left` привязана строго к `light.wiz_tunable_white_a347d1` (`4000 K`, `8 с` / `3 с`), `single_right` привязана к `light.wled_lobby` (`script.lobby_wled_toggle`), удалены старые `area_id: lobby` правила.
- **1.0.0** (2026-12-26) — первичная версия пакета светильника WLED прихожей.
