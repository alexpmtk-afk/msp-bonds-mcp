"""Document inspection guidance; no fetching, factual assertions or verdicts."""

# Generic review metadata, not private policy, financial advice or automated
# acceptance criteria. Documents are candidates, not interchangeable proofs.
# Each tuple: candidate document classes, inspection topics, review dependencies.
_INSPECTION = {
    "issue_identity": (
        ("Биржевая карточка", "Эмиссионные документы"),
        ("ISIN и регистрационный номер", "Юридический эмитент", "Валюта и статус выпуска"), ()),
    "issuer_identity": (
        ("Реестр юридических лиц", "Эмиссионные документы", "Раскрытие группы"),
        ("ИНН/ОГРН", "Юридический статус", "Связь эмитента и выпуска", "Периметр группы"),
        ("issue_identity",)),
    "coupon_terms": (
        ("Действующее решение о выпуске и изменения", "Официальный график платежей"),
        ("Тип купона", "Ставка или юридическая формула", "Периодичность и даты"),
        ("issue_identity",)),
    "principal_amortization": (
        ("Условия выпуска и изменения", "Официальный график погашений"),
        ("Непогашенный номинал", "Даты и суммы амортизации", "Окончательное погашение"),
        ("issue_identity",)),
    "offers_calls": (
        ("Условия выпуска", "Сообщения об офертах и досрочном погашении"),
        ("Тип опциона", "Дата, цена и порядок реализации", "Актуальность и изменения"),
        ("issue_identity",)),
    "seniority_security": (
        ("Эмиссионная документация", "Документы об обеспечении"),
        ("Очередность требований", "Гарант и объем гарантии", "Условия залога или отсутствие обеспечения"),
        ("issue_identity", "issuer_identity")),
    "coupon_entitlement": (
        ("Условия выпуска", "Официальный календарь корпоративных действий"),
        ("Дата фиксации прав", "Дата платежа", "Правила получения дохода"),
        ("coupon_terms",)),
    "issue_rating": (
        ("Рейтинговое действие и пресс-релиз", "Официальный реестр рейтингов"),
        ("Точный объект рейтинга", "Агентство и шкала", "Уровень и дата последнего действия"),
        ("issue_identity",)),
    "issuer_rating": (
        ("Рейтинговое действие и пресс-релиз", "Официальный реестр рейтингов"),
        ("Точное юридическое лицо", "Агентство и шкала", "Уровень, прогноз, статус"),
        ("issuer_identity",)),
    "rating_history": (
        ("История рейтинговых действий", "Официальные пресс-релизы"),
        ("Даты и изменения", "Отзыв или приостановка", "Причины изменений и актуальный статус"),
        ("issue_rating", "issuer_rating")),
    "payment_history": (
        ("Официальные сообщения о платежах", "Существенные факты"),
        ("Обязательство и срок", "Фактический платеж", "Задержки и урегулирование"),
        ("issue_identity",)),
    "financial_statements": (
        ("Отчетность РСБУ или МСФО", "Примечания", "Аудиторское заключение"),
        ("Периметр и стандарт", "Период и дата публикации", "Баланс, прибыль и денежные потоки",
         "Валюта, единицы и сопоставимость периодов", "Оговорки аудитора"),
        ("issuer_identity",)),
    "earnings_cashflow": (
        ("Отчет о финансовых результатах", "Отчет о движении денежных средств", "Примечания"),
        ("Выручка и прибыль", "Операционный денежный поток", "Капитальные затраты",
         "Определение EBITDA и корректировки", "Сопоставимые периоды"),
        ("financial_statements",)),
    "debt_cover": (
        ("Баланс", "Примечания о займах", "Отчет о финансовых результатах"),
        ("Краткосрочный и долгосрочный долг", "Денежные средства", "Процентные расходы",
         "Определение долга и EBITDA", "Период, единицы и метод расчета"),
        ("financial_statements", "earnings_cashflow")),
    "refinancing": (
        ("Примечания о долге и ликвидности", "Раскрытие финансирования"),
        ("График погашений", "Доступные кредитные линии", "Ограничения и источники ликвидности"),
        ("debt_cover",)),
    "covenants": (
        ("Кредитные соглашения и эмиссионные условия", "Примечания к отчетности"),
        ("Условия ковенантов", "Измеримые ограничения", "Нарушения, разрешения и последствия"),
        ("issuer_identity", "financial_statements")),
    "default_events": (
        ("Существенные факты", "Сообщения о неисполнении и реструктуризации"),
        ("Юридический объект", "Дата и тип события", "Сумма и текущее состояние", "Границы поиска"),
        ("issuer_identity",)),
    "bankruptcy_cases": (
        ("Реестр банкротств", "Карточки судебных дел"),
        ("Реквизиты лица", "Предмет и сумма требований", "Стадия и результат", "Границы поиска"),
        ("issuer_identity",)),
    "stress_case": (
        ("Проверенная отчетность", "Примечания о ликвидности", "Сценарный расчет"),
        ("Исходные предпосылки", "Чувствительность денежных потоков и долга",
         "Ограничения сценария и непроверенные значения"),
        ("earnings_cashflow", "debt_cover", "refinancing", "covenants")),
    "float_or_step": (
        ("Действующие условия выпуска и изменения", "Официальный график купонов"),
        ("База ставки и спред", "Даты определения", "Пределы и ступени", "Неизвестные параметры"),
        ("coupon_terms",)),
    "current_quote": (
        ("Биржевые рыночные данные",),
        ("Дата и время котировки", "Режим торгов", "Вид цены", "Задержка данных"),
        ("issue_identity",)),
    "market_depth": (
        ("Биржевой стакан или данные торгов",),
        ("Время и площадка", "Объем и спред", "Исторический оборот", "Наличие актуального стакана"),
        ("issue_identity", "current_quote")),
    "entry_cost": (
        ("Котировка и параметры выпуска", "Сведения о расходах", "Расчет"),
        ("Тип цены", "Номинал и НКД", "Комиссии и единицы", "Исходные допущения"),
        ("current_quote", "coupon_terms")),
    "cashflow_yield": (
        ("Официальный график платежей", "Условия выпуска", "Расчет"),
        ("Даты и суммы денежных потоков", "Цена и издержки", "Метод и сценарий",
         "Ограничения при неизвестных платежах"),
        ("coupon_terms", "principal_amortization", "offers_calls", "float_or_step", "entry_cost")),
    "peers_benchmark": (
        ("Сопоставимые публичные данные", "Описание метода сравнения"),
        ("Дата среза", "Сопоставимость сроков и условий", "Различия риска и качества данных"),
        ("cashflow_yield",)),
    "macro_context": (
        ("Публикации регулятора", "Официальная статистика"),
        ("Дата публикации", "Период показателя", "Единицы и допущения"), ()),
    "risk_conclusion": (
        ("Журнал доказательств", "Журнал незавершенных проверок"),
        ("Установленные факты", "Противоречия и существенные пробелы",
         "Ограничения выводов", "Происхождение сведений"),
        ("issue_identity", "issuer_identity", "coupon_terms", "principal_amortization",
         "offers_calls", "seniority_security", "coupon_entitlement", "issue_rating",
         "issuer_rating", "rating_history", "payment_history", "financial_statements",
         "earnings_cashflow", "debt_cover", "refinancing", "covenants", "default_events",
         "bankruptcy_cases", "stress_case", "float_or_step", "current_quote",
         "market_depth", "entry_cost", "cashflow_yield", "peers_benchmark", "macro_context")),
}


def build_document_requirements(check_codes):
    """Return candidate inspection topics and a deterministic review order.

    Dependencies indicate suggested review sequence, not a verification gate.
    They never imply that a check or a document is applicable or complete.
    """
    codes = list(check_codes)
    if len(codes) != len(set(codes)) or set(codes) != set(_INSPECTION):
        raise ValueError("DOCUMENT_GUIDANCE_CHECK_MISMATCH")
    result = {}
    remaining = set(codes)
    order = []
    for code in codes:
        docs, topics, deps = _INSPECTION[code]
        if not docs or not topics or len(deps) != len(set(deps)) or not set(deps) <= set(codes):
            raise ValueError("INVALID_DOCUMENT_GUIDANCE")
        result[code] = {
            "document_candidates": list(docs),
            "inspection_topics": list(topics),
            "review_after": list(deps),
            "status": "GUIDANCE_ONLY_NOT_VERIFIED",
        }
    while remaining:
        ready = [c for c in codes if c in remaining and set(result[c]["review_after"]) <= set(order)]
        if not ready:
            raise ValueError("DOCUMENT_GUIDANCE_DEPENDENCY_CYCLE")
        order.extend(ready)
        remaining.difference_update(ready)
    return {"guidance": result, "suggested_review_order": order,
            "observation_metadata": [
                "subject_identity", "source", "document_reference", "document_date",
                "reporting_period_if_applicable", "locator", "retrieved_at",
                "unit_and_currency_if_applicable", "verification_status",
            ]}
