# VFX Pipeline Strategy: Veo 3.1 Neon Smoke Generation

## Роль: Джули №1 (Арт-директор VFX)

Моя задача как Арт-директора — утилизировать 25 000 кредитов Veo 3.1 для создания идеальных зацикленных видеотекстур (seamless loops) переливающегося неонового дыма. Эти видео будут использоваться на нашем 3D-сайте ("Око Бури") в качестве гипнотического фона на невидимой сфере.

### Продакшн-план (Утилизация 25 000 кредитов)
У нас есть бюджет в 25 000 генераций (по ~1190 в сутки). Мы не будем тратить всё на один единственный промпт, мы создадим "Библиотеку Состояний" (State Library) нашего дыма.

**План распределения генераций:**
1. **Тестовая фаза (День 1 - 50 генераций):** Отладка идеального промпта. Мы сгенерируем 50 вариантов базового промпта (представлен ниже), чтобы выбрать 1-2 идеальных по динамике и чистоте черного фона.
2. **Массовая генерация (Дни 2-10 - 10 000 генераций):** Разделяем на 4 категории:
   - *Спокойный (Idle):* Очень медленный, лениво переливающийся дым (для состояния покоя).
   - *Реактивный (Reactive/Ripple):* Дым с легкими импульсами и "встрясками", имитирующий реакцию на ввод текста или движение мыши.
   - *Био-кибернетический (Bio-cyber):* Более плотный, с ярко выраженными неоновыми "венами" и синапсами, как на референсе.
   - *Турбулентный (Turbulent):* Для Акта "Сингулярность", когда дым сгущается и закручивается в центре экрана.
3. **Отбор и селекция (Дни 11-16 - 10 000 генераций):** Масштабирование лучших результатов из предыдущей фазы. Генерация бесшовных вариаций.
4. **Резерв (Около 5 000 кредитов):** Оставляем на случай, если понадобятся специфические текстуры для других элементов или новых идей (например, текстуры самих нейронов).

---

### Идеальный тестовый промпт для Veo 3.1

Этот промпт составлен так, чтобы нейросеть поняла физику газов, нужную нам палитру и обязательное условие абсолютной пустоты на фоне.

**PROMPT (English, for best Veo 3.1 understanding):**
> "Cinematic, hypnotic macro photography of a glowing, translucent bio-cybernetic fluid resembling thick neon smoke. The smoke is composed of luminous cyan, neon pink, and vibrant purple hues, blending and shifting seamlessly. The background is pitch black, absolute darkness. The fluid exhibits lazy, slow, fluid dynamics, smoothly rolling and curling, but occasionally experiences a subtle, unpredictable vibration or ripple effect, like an electrical impulse passing through it. Seamless looping aesthetic, organic and fluid motion, highly detailed, 8k resolution, volumetric lighting, no borders, no shapes, just the ethereal flowing substance."

**Почему именно такой промпт?**
- `Cinematic, hypnotic macro photography` — задает высочайшее качество и детализацию.
- `thick neon smoke` / `bio-cybernetic fluid` — комбинирует органику и киберпанк.
- `cyan, neon pink, and vibrant purple` — строго по вашему референсу (Saved_Frame).
- `pitch black, absolute darkness` — критически важно для наложения видеотекстуры (VideoTexture) в Three.js с вырезанием черного фона.
- `lazy, slow, fluid dynamics` + `subtle, unpredictable vibration` — ваша задумка о ленивом движении с легкими встрясками.
- `Seamless looping aesthetic` — команда для нейросети попытаться сделать начало и конец видео максимально похожими для бесконечного воспроизведения.