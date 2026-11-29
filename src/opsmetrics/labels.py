"""운영 화면(console /ops)이 쓰는 라벨(영어 원문, 한국어는 콘솔 카탈로그). 한국어 보고서(ops.opsreport)는 같은 이름을 따로 둔다. 데이터 수집·심사 지표 산출은 콘솔 타임라인 상태 라벨과 같고, assess만 에이전트 단계 이름 '신용 평가'를 쓴다(타임라인 라벨은 '에이전트 평가')."""

STEP_LABELS = {"consent": "Consent", "assemble": "Data collection", "classify": "Transaction classification",
               "underwrite": "Underwriting metrics", "policy": "Policy decision", "assess": "Credit assessment"}
AXIS_LABELS = {"industry": "Industry", "region": "Region", "business_age_band": "Business age"}
