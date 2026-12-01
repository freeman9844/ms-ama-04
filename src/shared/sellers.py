"""USD 마켓플레이스 셀러 카탈로그(장면 셀러·부하 셀러). 콘솔 라벨과 mock 데이터 생성이 함께 쓴다."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from shared.segments import LOAD_GRID


@dataclass(frozen=True)
class UsdSeller:
    business_name: str
    representative: str
    region: str
    industry: str
    supplier: str
    weekly_sales_cents: int
    channel_percent: tuple[tuple[str, int], ...]
    history_months: int = 12
    suspension_days_ago: int | None = None
    # 심사 원형(건강·신고 불일치·스트레스·이력 부족·양도)별 정책 판정이 나도록 USD 장부에 얹는 위험 레버.
    business_age_months: int = 38
    rating: float = 4.8
    return_rate: Decimal | None = None  # None이면 기본 반품률(mockapis.sellerdata.usd.BASE_RETURN_RATE)
    inventory_percent: int = 50  # 영업일마다 주 매출의 이 비율 ÷ 5를 재고로 매입한다
    risk: Literal["stressed", "assigned"] | None = None
    # 대안데이터 장면용 선택 레버. 기본값은 기존 장부를 그대로 만든다.
    season_percent: tuple[int, ...] | None = None  # 1~12월 일 매출·재고 매입 배수(%)
    owner_floor_percent: int = 200  # 금요일 사주 인출 후 남기는 잔고(주 매출 대비 %)
    tax_declared_percent: int = 100  # 세무 신고액 = 월 정산 순액 × 이 비율 // 100
    growth_days: int = 0  # 기준일 growth_days일 전부터 일 매출·재고 매입에 growth_percent를 곱한다
    growth_percent: int = 100
    offset_rise_days: int = 0  # 기준일 offset_rise_days일 전 이후 지급분에 offset_rise_rate를 상계한다
    offset_rise_rate: Decimal = Decimal(0)
    advance_label: str | None = None  # 선정산 입금 적요. None이면 mockapis.sellerdata.usd.ADVANCE_DESCRIPTION
    market_months: int | None = None
    cancel_rate: Decimal | None = None

    def __post_init__(self):
        if self.season_percent is not None and len(self.season_percent) != 12:
            raise ValueError("season_percent must have 12 monthly values")


USD_CHANNEL_NAMES = {"coupang": "Coupang", "naver_smart_store": "Naver Smart Store", "11st": "11st",
                     "ebay": "eBay", "qoo10": "Qoo10"}
# 주문일부터 지급까지 영업일. eBay는 매일 지급, Qoo10은 구매 확정 뒤 정산이라 길다.
USD_PAYOUT_BUSINESS_DAYS = {"naver_smart_store": 5, "coupang": 20, "11st": 12, "ebay": 2, "qoo10": 8}
# 해외 판매 채널: K-뷰티·식품·패션·반려·완구는 Qoo10(일본·동남아), 그 밖(수공예·리빙·전자·스포츠)은 eBay(미국).
QOO10_INDUSTRIES = frozenset({"Food", "Beauty", "Apparel", "Pet supplies", "Health", "Toys", "Character goods"})
CROSS_BORDER_CODES = frozenset({"ebay", "qoo10"})


def cross_border_code(industry: str) -> str:
    return "qoo10" if industry in QOO10_INDUSTRIES else "ebay"


def _general(industry: str) -> tuple[tuple[str, int], ...]:
    return ("coupang", 45), ("naver_smart_store", 40), (cross_border_code(industry), 15)


def _studio(industry: str) -> tuple[tuple[str, int], ...]:
    return ("naver_smart_store", 85), (cross_border_code(industry), 15)


_RETAIL = (("coupang", 50), ("naver_smart_store", 35), ("11st", 15))
_TWO_MARKETS = (("coupang", 55), ("naver_smart_store", 45))
USD_SELLERS = {
    "seller-bakery-20": UsdSeller("Daejeon Bakery", "Yun Boksun", "Daejeon", "Food", "Geumgang Flour",
                                  420_000, _general("Food")),
    "seller-petfood-07": UsdSeller("Gwanggyo Pet Food Lab", "Shin Hyewon", "Suwon", "Pet supplies",
                                   "Natural Pet Foods", 510_000, _general("Pet supplies"),
                                   suspension_days_ago=40),
    "seller-knitroom-04": UsdSeller("Pangyo Hand-Knit Studio", "Yun Jia", "Seongnam", "Handmade",
                                    "Thread and Needle", 315_000, (("naver_smart_store", 87), ("ebay", 13)), 4,
                                    business_age_months=8),
    "seller-dailylook-01": UsdSeller("Seongsu Daily Look", "Kim Minsu", "Seoul", "Apparel",
                                     "Dongdaemun Fabric", 620_000,
                                     (("naver_smart_store", 45), ("coupang", 35), ("qoo10", 20))),
    "seller-mangwon-02": UsdSeller("Mangwon Table Market", "Choi Yeonghui", "Seoul", "Food",
                                   "Hankki Foods", 390_000, _RETAIL),
    "seller-glowlab-03": UsdSeller("Haeundae Beauty Lab", "Jeong Daeho", "Busan", "Beauty",
                                   "Cos Lab", 480_000, _general("Beauty"), risk="stressed"),
    "seller-candle-05": UsdSeller("Yeonnam Candle Works", "Seo Jiu", "Seoul", "Home and living",
                                  "Soy Wax Korea", 225_000, _studio("Home and living")),
    "seller-gearstore-06": UsdSeller("Yongsan Gear Store", "Hwang Jaeseok", "Seoul", "Electronics",
                                     "Hanbit Electronics", 695_000, _RETAIL),
    "seller-ceramic-08": UsdSeller("Icheon Pottery Studio", "Jang Inho", "Icheon", "Handmade",
                                   "Yeoju Clay", 195_000, _studio("Handmade"), return_rate=Decimal(".18")),
    "seller-kimchi-09": UsdSeller("Jeonju Hansang Kimchi", "Jeon Sunja", "Jeonju", "Food",
                                  "Honam Produce", 385_000, _general("Food")),
    "seller-linen-10": UsdSeller("Euljiro Linen", "Ryu Sangcheol", "Seoul", "Apparel",
                                 "Daegu Textiles", 410_000, _general("Apparel")),
    "seller-skinlab-11": UsdSeller("Daegu Skin Lab", "Son Yeji", "Daegu", "Beauty",
                                   "Dalbit Cosmetics", 375_000, _RETAIL, risk="stressed"),
    "seller-kitchen-12": UsdSeller("Incheon Kitchenware", "O Changsu", "Incheon", "Home and living",
                                   "Steel Living", 340_000, _RETAIL),
    "seller-cable-13": UsdSeller("Guro Cable Mall", "Lee Gangsan", "Seoul", "Electronics",
                                 "Tech Line", 455_000, _RETAIL, risk="stressed"),
    "seller-leather-14": UsdSeller("Seongsu Leather Studio", "Mun Taesik", "Seoul", "Handmade",
                                   "Seongsu Leather Supply", 170_000, _studio("Handmade"), 4, business_age_months=8),
    "seller-tangerine-15": UsdSeller("Jeju Tangerine Day", "Gang Misuk", "Jeju", "Food",
                                     "Seogwipo Citrus", 270_000, _general("Food")),
    "seller-petcare-16": UsdSeller("Bundang Pet Care Shop", "Kim Sohui", "Seongnam", "Pet supplies",
                                   "Pet and Life", 295_000, _TWO_MARKETS),
    "seller-tint-17": UsdSeller("Hongdae Tint House", "Bak Hana", "Seoul", "Beauty",
                                "Cos Lab", 165_000, _studio("Beauty"), 4, business_age_months=8),
    "seller-sofa-18": UsdSeller("Gwangju Sofa Factory", "Na Jeonghun", "Gwangju", "Home and living",
                                "Honam Timber", 570_000, _general("Home and living"), risk="stressed"),
    "seller-streetfit-19": UsdSeller("Dongdaemun Street Fit", "Choi Wonbin", "Seoul", "Apparel",
                                     "Dongdaemun Fabric", 275_000, _TWO_MARKETS, 4,
                                     business_age_months=8, rating=3.8, inventory_percent=60),
    "seller-mugshop-21": UsdSeller("Yeonnam Mug Shop", "Byeon Jaemin", "Seoul", "Home and living",
                                   "Hanyang Ceramics", 325_000, _general("Home and living"), risk="assigned",
                                   inventory_percent=65),
    # USD-only scene sellers (no won-denominated persona). Each one isolates one alt-data policy scene.
    "seller-snackbox-22": UsdSeller("Mapo Snack Box", "Han Seoyeon", "Seoul", "Food", "Mapo Confectionery",
                                    300_000, (("naver_smart_store", 60), ("qoo10", 40)),
                                    owner_floor_percent=40),
    "seller-campgear-23": UsdSeller("Gapyeong Camp Gear", "Kwon Dohyun", "Gapyeong", "Sports",
                                    "Outdoor Korea", 380_000, _general("Sports"),
                                    season_percent=(20, 20, 50, 100, 120, 90, 60, 60, 200, 280, 250, 60),
                                    market_months=40),
    "seller-teahouse-24": UsdSeller("Boseong Tea House", "Lim Eunji", "Boseong", "Food", "Boseong Green Tea",
                                    300_000, _general("Food"), tax_declared_percent=40),
    "seller-phonecase-25": UsdSeller("Sinchon Phone Case", "Yoo Junho", "Seoul", "Electronics", "Case Factory",
                                     200_000, _TWO_MARKETS, 4, business_age_months=8, rating=4.3,
                                     market_months=7),
    "seller-toyland-26": UsdSeller("Bucheon Toy Land", "Cha Minji", "Bucheon", "Toys", "Toy Korea",
                                   350_000, _general("Toys"), cancel_rate=Decimal(".13")),
    "seller-vitamin-27": UsdSeller("Ilsan Vitamin House", "Baek Seungwoo", "Goyang", "Health", "Nature Health",
                                   360_000, _TWO_MARKETS, risk="assigned", advance_label="Marketplace payout"),
    "seller-golfgear-28": UsdSeller("Yongin Golf Gear", "Nam Kyungho", "Yongin", "Sports", "Golf Pro Supply",
                                    520_000, _RETAIL, offset_rise_days=90, offset_rise_rate=Decimal(".08")),
    "seller-popup-29": UsdSeller("Seongsu Popup Goods", "Jo Yerin", "Seoul", "Character goods", "Character Lab",
                                 120_000, (("coupang", 70), ("naver_smart_store", 30)), inventory_percent=30,
                                 growth_days=40, growth_percent=300),
}
USD_ONLY_SELLER_IDS = ("seller-snackbox-22", "seller-campgear-23", "seller-teahouse-24", "seller-phonecase-25",
                       "seller-toyland-26", "seller-vitamin-27", "seller-golfgear-28", "seller-popup-29")


# 데모 순서: 장면 셀러 01~21, 그다음 USD 전용 장면 셀러 22~29. mockapis.demo.USD_SCENE_SEEDS와 콘솔 목록이 쓴다.
USD_SCENE_SELLER_IDS = (
    "seller-dailylook-01", "seller-mangwon-02", "seller-glowlab-03", "seller-knitroom-04", "seller-candle-05",
    "seller-gearstore-06", "seller-petfood-07", "seller-ceramic-08", "seller-kimchi-09", "seller-linen-10",
    "seller-skinlab-11", "seller-kitchen-12", "seller-cable-13", "seller-leather-14", "seller-tangerine-15",
    "seller-petcare-16", "seller-tint-17", "seller-sofa-18", "seller-streetfit-19", "seller-bakery-20",
    "seller-mugshop-21", *USD_ONLY_SELLER_IDS,
)

# 부하 셀러(운영 지표 배치용 합성 신청자, shared.segments.LOAD_GRID). 업종마다 상호 8개를 격자 순서대로 쓴다.
LOAD_BUSINESS_NAMES: dict[str, tuple[str, ...]] = {
    "Apparel": ("Today's Fit", "Mono Daily", "Linen & Co", "Street Mood", "Urban Closet", "Denim House", "Soft Knit",
                "Weekend Look"),
    "Beauty": ("Glow Lab", "Hydration Studio", "Pure Skin Shop", "Daily Cos", "Bloom Beauty", "Clean & Glow",
               "Rosemary Lab", "Essential by Me"),
    "Food": ("Farm Pantry", "Jeju Tangerine Farm", "Grandma's Side Dishes", "Sea Table", "Grain Store",
             "Warm Lunchbox", "Clean Hanwoo Mall", "Sunshine Fruit Shop"),
    "Home and living": ("Home Space", "Wood & Home", "Modern Kitchen", "Cozy Bedding", "Art of Tidying", "Green Plant",
                        "Rattan House", "Ceramic Day"),
    "Electronics": ("Pixel Gear", "Tech Box", "Mobile Plus", "Cable Market", "Smart Accessory", "Gaming Zone",
                    "Audio Lab", "Charging Studio"),
    "Pet supplies": ("Mungnyang Shop", "Pet Meal Kitchen", "Wagging Tail", "Kitty Table", "Walkies", "Pet Care Lab",
                     "Dog & Cat", "Fluffy Market"),
}
LOAD_NAMES_PER_INDUSTRY = 8
# 업종별 (매입처, 채널 비중). 대표자는 업종 성 × 순번 이름이라 48명이 모두 다르다.
_LOAD_INDUSTRY: dict[str, tuple[str, tuple[tuple[str, int], ...]]] = {
    "Apparel": ("Dongdaemun Fabric", (("naver_smart_store", 45), ("coupang", 35), ("qoo10", 20))),
    "Beauty": ("Cos Lab", (("naver_smart_store", 50), ("coupang", 30), ("qoo10", 20))),
    "Food": ("Hankki Foods", (("coupang", 45), ("naver_smart_store", 40), ("11st", 15))),
    "Home and living": ("Steel Living", (("naver_smart_store", 50), ("coupang", 30), ("11st", 20))),
    "Electronics": ("Tech Line", _RETAIL),
    "Pet supplies": ("Natural Pet Foods", (("coupang", 50), ("naver_smart_store", 35), ("qoo10", 15))),
}
_LOAD_SURNAMES = ("Kim", "Lee", "Park", "Choi", "Jung", "Kang")
_LOAD_GIVEN_NAMES = ("Minjun", "Seoyeon", "Jiho", "Haeun", "Doyun", "Sua", "Yejun", "Jiwoo")
# 부하 원형별 위험 레버: 건강은 기본값, 신고 불일치는 신고액 60%, 스트레스는 기준일 60일 전부터 매출 하락, 이력 부족은 4개월 장부.
_LOAD_LEVERS: dict[str, dict] = {
    "healthy": {},
    "mismatch": {"tax_declared_percent": 60},
    "stress": {"risk": "stressed"},
    "thin": {"history_months": 4},
}


def _load_sellers() -> dict[str, UsdSeller]:
    seen: dict[str, int] = {}
    sellers = {}
    for a in LOAD_GRID:
        index = seen[a.industry] = seen.get(a.industry, -1) + 1
        industry = list(LOAD_BUSINESS_NAMES).index(a.industry)
        slot = industry * LOAD_NAMES_PER_INDUSTRY + index
        supplier, channels = _LOAD_INDUSTRY[a.industry]
        sellers[a.applicant_id] = UsdSeller(
            LOAD_BUSINESS_NAMES[a.industry][index % LOAD_NAMES_PER_INDUSTRY],
            f"{_LOAD_SURNAMES[industry]} {_LOAD_GIVEN_NAMES[index % len(_LOAD_GIVEN_NAMES)]}",
            a.region, a.industry, supplier, 250_000 + (slot * 41_000) % 450_000, channels,
            business_age_months=a.business_age_months, **_LOAD_LEVERS[a.archetype])
    return sellers


LOAD_SELLERS = _load_sellers()


def usd_seller(applicant_id: str) -> UsdSeller:
    """장면 셀러와 부하 셀러를 함께 찾는다. 모르는 신청인이면 KeyError."""
    return USD_SELLERS[applicant_id] if applicant_id in USD_SELLERS else LOAD_SELLERS[applicant_id]
