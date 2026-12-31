"""
中英文球队与联赛映射、同场赛事匹配工具
"""

from __future__ import annotations

import re
import unicodedata

# 竞彩常见中文联赛 -> 平博英文联赛关键字（用于按联赛名过滤，支持包含匹配）
LEAGUE_TO_PINNACLE_KEYWORDS: dict[str, list[str]] = {
    "英超": ["England - Premier League"],
    "英冠": ["England - Championship"],
    "英甲": ["England - League 1", "England - League One"],
    "英乙": ["England - League 2", "England - League Two"],
    "英足总杯": ["England - FA Cup"],
    "足总杯": ["England - FA Cup"],
    "英联杯": ["England - EFL Cup", "England - League Cup"],
    "西甲": ["Spain - La Liga"],
    "西乙": ["Spain - La Liga 2", "Spain - Segunda"],
    "国王杯": ["Spain - Copa del Rey"],
    "德甲": ["Germany - Bundesliga"],
    "德乙": ["Germany - 2. Bundesliga", "Germany - Bundesliga 2"],
    "德国杯": ["Germany - DFB Pokal"],
    "意甲": ["Italy - Serie A"],
    "意乙": ["Italy - Serie B"],
    "意大利杯": ["Italy - Coppa Italia"],
    "法甲": ["France - Ligue 1"],
    "法乙": ["France - Ligue 2"],
    "法国杯": ["France - Coupe de France"],
    "荷甲": ["Netherlands - Eredivisie"],
    "荷乙": ["Netherlands - Eerste Divisie"],
    "葡超": ["Portugal - Primeira Liga", "Portugal - Liga Portugal"],
    "葡甲": ["Portugal - Liga Portugal 2"],
    "苏超": ["Scotland - Premiership"],
    "苏冠": ["Scotland - Championship"],
    "土超": ["Turkey - Super Lig"],
    "比甲": ["Belgium - First Division A", "Belgium - Pro League"],
    "瑞士超": ["Switzerland - Super League"],
    "奥甲": ["Austria - Bundesliga"],
    "丹超": ["Denmark - Superliga"],
    "希超": ["Greece - Super League"],
    "波兰超": ["Poland - Ekstraklasa"],
    "挪超": ["Norway - Eliteserien"],
    "瑞超": ["Sweden - Allsvenskan"],
    "日职": ["Japan - J1 League", "Japan - J-League"],
    "日乙": ["Japan - J2 League"],
    "J联赛": ["Japan - J1 League", "Japan - J-League"],
    "韩职": ["South Korea - K League 1"],
    "韩K2": ["South Korea - K League 2"],
    "澳超": ["Australia - A-League", "Australia - A League"],
    "美职": ["USA - MLS", "Major League Soccer"],
    "巴甲": ["Brazil - Serie A"],
    "墨超": ["Mexico - Liga MX"],
    "沙特联": ["Saudi Arabia - Pro League"],
    "欧冠": ["UEFA - Champions League"],
    "欧联": ["UEFA - Europa League"],
    "欧罗巴": ["UEFA - Europa League"],
    "欧协联": ["UEFA - Conference League"],
    "欧会杯": ["UEFA - Conference League"],
}

TEAM_NAME_MAP: dict[str, str] = {
    # 英超 / 英冠 / 英甲 / 英乙
    "阿森纳": "arsenal", "利物浦": "liverpool", "曼城": "manchester city", "曼彻斯特城": "manchester city",
    "曼联": "manchester united", "曼彻斯特联": "manchester united", "切尔西": "chelsea",
    "热刺": "tottenham", "托特纳姆热刺": "tottenham",
    "纽卡斯尔": "newcastle", "纽卡斯尔联": "newcastle", "纽卡": "newcastle",
    "阿斯顿维拉": "aston villa", "维拉": "aston villa",
    "布莱顿": "brighton", "西汉姆联": "west ham", "西汉姆": "west ham",
    "谢菲联": "sheffield united", "谢菲尔德": "sheffield united", "谢菲尔德联": "sheffield united",
    "谢周三": "sheffield wednesday", "谢菲星期三": "sheffield wednesday", "谢星期三": "sheffield wednesday",
    "富勒姆": "fulham", "布伦特福德": "brentford", "布伦特": "brentford",
    "水晶宫": "crystal palace", "埃弗顿": "everton", "狼队": "wolverhampton", "伍尔弗汉普顿": "wolverhampton",
    "伯恩茅斯": "bournemouth", "诺丁汉森林": "nottingham forest", "诺丁汉": "nottingham forest",
    "莱斯特城": "leicester", "莱斯特": "leicester", "南安普顿": "southampton", "南安普敦": "southampton",
    "利兹联": "leeds", "伊普斯": "ipswich", "伊普斯维奇": "ipswich",
    "考文垂": "coventry", "赫尔城": "hull", "桑德兰": "sunderland",
    "伯恩利": "burnley", "卢顿": "luton", "米德尔斯": "middlesbrough", "米德尔斯堡": "middlesbrough", "米堡": "middlesbrough",
    "西布朗": "west brom", "西布罗姆": "west brom", "西布罗姆维奇": "west brom", "西布朗维奇": "west brom",
    "诺维奇": "norwich", "沃特福德": "watford",
    "布里斯托": "bristol city", "布里斯托城": "bristol city", "布里斯托尔": "bristol city", "布流浪": "bristol rovers",
    "斯旺西": "swansea", "米尔沃尔": "millwall",
    "普雷斯顿": "preston", "布莱克本": "blackburn", "斯托克城": "stoke",
    "女王公园": "queens park rangers", "女王巡游": "queens park rangers", "女王公园巡游者": "queens park rangers", "巡游者": "queens park rangers",
    "德比郡": "derby", "牛津联": "oxford",
    "朴茨茅斯": "portsmouth", "朴次茅斯": "portsmouth", "卡迪夫城": "cardiff", "加的夫城": "cardiff", "加的夫": "cardiff", "普利茅斯": "plymouth",
    "伯明翰": "birmingham", "雷克瑟姆": "wrexham", "雷克斯": "wrexham", "查尔顿": "charlton",
    "博尔顿": "bolton", "林肯城": "lincoln", "罗瑟汉姆": "rotherham", "维冈": "wigan",
    "布莱克浦": "blackpool", "哈德斯菲": "huddersfield", "雷丁": "reading", "巴恩斯利": "barnsley", "彼得堡联": "peterborough",
    "威科姆": "wycombe", "韦康比": "wycombe", "斯托克港": "stockport", "曼斯菲尔": "mansfield",
    "斯蒂夫尼": "stevenage", "埃克塞特": "exeter", "剑桥联": "cambridge", "北安普敦": "northampton", "北安普顿": "northampton",
    "克劳利": "crawley", "伯顿": "burton", "什鲁斯": "shrewsbury", "莱顿东方": "leyton orient",
    "唐卡斯特": "doncaster", "布拉德福": "bradford", "温布尔登": "wimbledon", "沃尔索尔": "walsall",
    # 西甲 / 西乙
    "皇马": "real madrid", "皇家马德里": "real madrid", "巴萨": "barcelona", "巴塞罗那": "barcelona",
    "马竞": "atletico madrid", "马德里竞技": "atletico madrid",
    "阿拉维斯": "alaves", "西班牙人": "espanyol", "毕尔巴鄂": "athletic bilbao",
    "皇家社会": "real sociedad", "比利亚雷亚尔": "villarreal", "比利亚雷": "villarreal",
    "贝蒂斯": "betis", "塞维利亚": "sevilla", "瓦伦西亚": "valencia", "巴伦西亚": "valencia",
    "赫罗纳": "girona", "塞尔塔": "celta", "奥萨苏纳": "osasuna",
    "马洛卡": "mallorca", "赫塔费": "getafe", "巴列卡诺": "rayo vallecano",
    "拉斯帕尔": "las palmas", "莱加内斯": "leganes", "巴拉多利": "valladolid",
    "莱万特": "levante", "埃尔切": "elche", "奥维耶多": "oviedo",
    "桑坦德竞技": "racing santander", "桑坦德": "racing santander", "拉科": "deportivo", "拉科鲁尼亚": "deportivo",
    "阿尔梅里": "almeria", "格拉纳达": "granada", "加的斯": "cadiz",
    "希洪竞技": "sporting gijon", "萨拉戈萨": "zaragoza", "马拉加": "malaga",
    # 德甲 / 德乙
    "拜仁": "bayern", "拜仁慕尼黑": "bayern", "帕德博恩": "paderborn", "多特蒙德": "dortmund", "多特": "dortmund",
    "勒沃库森": "leverkusen", "莱比锡": "leipzig", "莱比锡红牛": "leipzig", "莱红牛": "leipzig",
    "法兰克福": "frankfurt", "斯图加特": "stuttgart", "比勒菲尔德": "bielefeld",
    "比勒费": "bielefeld", "德累斯顿": "dresden", "弗赖堡": "freiburg",
    "沃尔夫斯堡": "wolfsburg", "沃尔夫斯": "wolfsburg", "门兴": "monchengladbach",
    "美因茨": "mainz", "奥格斯堡": "augsburg", "科隆": "koln",
    "霍芬海姆": "hoffenheim", "不来梅": "werder bremen", "云达不来梅": "werder bremen", "柏林联合": "union berlin",
    "海登海姆": "heidenheim", "圣保利": "st. pauli", "波鸿": "bochum",
    "基尔": "holstein kiel", "汉堡": "hamburger", "沙尔克": "schalke", "沙尔克04": "schalke",
    "埃沃斯堡": "elversberg", "艾禾斯堡": "elversberg", "柏林赫塔": "hertha", "汉诺威": "hannover",
    "杜塞尔多": "dusseldorf", "杜塞尔多夫": "dusseldorf",
    "凯泽斯劳": "kaiserslautern", "凯泽斯劳滕": "kaiserslautern",
    "卡尔斯鲁": "karlsruher", "卡尔斯鲁厄": "karlsruher", "纽伦堡": "nurnberg",
    "马格德堡": "magdeburg", "达姆施塔": "darmstadt", "达姆施塔特": "darmstadt", "菲尔特": "furth",
    # 意甲 / 意乙
    "国米": "inter", "国际米兰": "inter", "AC米兰": "ac milan", "尤文": "juventus", "尤文图斯": "juventus",
    "那不勒斯": "napoli", "罗马": "roma", "博洛尼亚": "bologna", "拉齐奥": "lazio", "亚特兰大": "atalanta",
    "佛罗伦萨": "fiorentina", "都灵": "torino", "乌迪内斯": "udinese",
    "热那亚": "genoa", "卡利亚里": "cagliari", "帕尔马": "parma",
    "维罗纳": "verona", "莱切": "lecce", "恩波利": "empoli",
    "威尼斯": "venezia", "蒙扎": "monza", "科莫": "como",
    "萨索洛": "sassuolo", "比萨": "pisa", "斯佩齐亚": "spezia", "弗洛西诺": "frosinone", "弗洛西诺内": "frosinone",
    "克雷莫纳": "cremonese", "巴勒莫": "palermo", "桑普多利": "sampdoria", "桑普多利亚": "sampdoria",
    # 法甲 / 法乙
    "巴黎": "paris saint germain", "巴黎圣曼": "paris saint germain", "巴黎圣日耳曼": "paris saint germain",
    "图卢兹": "toulouse", "马赛": "marseille", "摩纳哥": "monaco", "里尔": "lille", "里昂": "lyon", "尼斯": "nice",
    "朗斯": "lens", "雷恩": "rennes", "斯特拉斯": "strasbourg", "斯特拉斯堡": "strasbourg", "布雷斯特": "brest",
    "南特": "nantes", "兰斯": "reims", "欧塞尔": "auxerre", "昂热": "angers",
    "勒阿弗尔": "le havre", "圣埃蒂安": "saint-etienne", "蒙彼利埃": "montpellier",
    "洛里昂": "lorient", "梅斯": "metz", "巴黎FC": "paris fc", "特鲁瓦": "troyes", "罗德兹": "rodez", "勒芒": "le mans",
    # 荷甲 / 葡超 / 苏超 / 欧战高频
    "阿贾克斯": "ajax", "埃因霍温": "psv", "费耶诺德": "feyenoord",
    "阿尔克马": "az alkmaar", "阿尔克马尔": "az alkmaar", "特温特": "twente", "乌德勒支": "utrecht",
    "SBV精英": "excelsior", "鹿特丹精英": "excelsior", "威廉二世": "willem ii", "阿尔梅勒": "almere", "坎布尔": "cambuur",
    "奈梅亨": "nec", "海伦芬": "heerenveen", "前进之鹰": "go ahead",
    "鹿特丹斯": "sparta rotterdam", "鹿特丹斯巴达": "sparta rotterdam", "布雷达": "nac breda", "福图纳": "fortuna sittard",
    "兹沃勒": "zwolle", "赫拉克勒": "heracles", "格罗宁根": "groningen",
    "本菲卡": "benfica", "波尔图": "porto", "葡萄牙体育": "sporting", "葡体": "sporting", "里斯本": "sporting",
    "布拉加": "braga", "吉马良斯": "guimaraes", "圣克拉拉": "santa clara",
    "法马利康": "famalicao", "莫雷伦斯": "moreirense", "摩雷伦斯": "moreirense", "里奥阿维": "rio ave",
    "卡萨皮亚": "casa pia", "埃斯托里": "estoril", "埃斯托里尔": "estoril", "葡国民": "nacional", "国民队": "nacional", "阿尔维卡": "alverca",
    "吉尔维森": "gil vicente", "吉维森特": "gil vicente", "阿罗卡": "arouca", "博阿维斯": "boavista", "阿马多拉": "amadora",
    "凯尔特人": "celtic", "流浪者": "rangers", "格拉斯哥流浪者": "rangers", "阿伯丁": "aberdeen", "马瑟韦尔": "motherwell",
    "哈茨": "hearts", "希伯尼安": "hibernian", "邓迪联": "dundee united", "邓迪FC": "dundee", "圣米伦": "st mirren", "基尔马诺": "kilmarnock", "罗斯郡": "ross county", "圣约翰斯": "st johnstone",
    "加拉塔萨": "galatasaray", "费内巴切": "fenerbahce", "贝西克塔": "besiktas", "布鲁日": "club brugge",
    "安德莱赫": "anderlecht", "根特": "gent", "亨克": "genk", "圣吉罗斯": "union saint gilloise", "圣吉联": "union saint gilloise",
    "奥林匹亚": "olympiacos", "帕纳辛纳": "panathinaikos", "塞萨洛尼": "paok", "雅典AEK": "aek athens",
    "萨尔茨堡": "salzburg", "格拉茨": "sturm graz", "林茨": "lask", "年轻男孩": "young boys", "年轻人": "young boys", "巴塞尔": "basel",
    "布拉格斯": "sparta prague", "斯拉维亚": "slavia prague", "比尔森": "viktoria plzen", "萨格勒布": "dinamo zagreb",
    "中日德兰": "midtjylland", "哥本哈根": "copenhagen", "马尔默": "malmo", "博德闪耀": "bodo glimt", "莫尔德": "molde", "布兰": "brann",
    # 澳超 / 日职 / 韩职 / 美职
    "西悉尼": "western sydney", "珀斯光荣": "perth glory", "珀斯": "perth glory",
    "墨尔本城": "melbourne city", "墨尔本胜": "melbourne victory", "墨胜利": "melbourne victory",
    "悉尼FC": "sydney fc", "中央海岸": "central coast", "布里斯班": "brisbane roar",
    "纽喷气机": "newcastle jets", "纽卡喷气": "newcastle jets", "纽卡斯尔喷气机": "newcastle jets",
    "阿德莱德": "adelaide united", "惠灵顿": "wellington phoenix", "奥克兰FC": "auckland fc", "麦克阿瑟": "macarthur", "西部联": "western united",
    "东京FC": "tokyo", "川崎前锋": "kawasaki", "浦和红钻": "urawa",
    "名古屋鲸": "nagoya", "大阪樱花": "cerezo osaka", "鹿岛鹿角": "kashima", "横滨水手": "yokohama",
    "广岛三箭": "sanfrecce", "神户胜利": "vissel kobe", "大阪钢巴": "gamba osaka",
    "福冈黄蜂": "avispa fukuoka", "町田泽维": "machida zelvia", "柏太阳神": "kashiwa reysol", "京都不死": "kyoto sanga",
    "湘南海洋": "shonan", "东京绿茵": "tokyo verdy", "清水鼓动": "shimizu", "横滨FC": "yokohama fc", "新泻天鹅": "niigata", "新潟天鹅": "niigata",
    "全北现代": "jeonbuk", "仁川联": "incheon", "蔚山现代": "ulsan", "蔚山HD": "ulsan",
    "浦项制铁": "pohang", "首尔FC": "seoul", "江原FC": "gangwon", "光州FC": "gwangju", "济州联": "jeju", "水原FC": "suwon fc", "大田市民": "daejeon", "金泉尚武": "gimcheon",
}

_LATIN_TRANS = str.maketrans({"ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d", "Đ": "d", "ß": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe"})
_NOISE_TOKENS = {"fc", "afc", "sc", "cf", "ac", "clube", "de"}


def norm_en(text: str) -> str:
    s = str(text or "").translate(_LATIN_TRANS)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", s).split())


def cn_to_en(cn_name: str) -> str:
    cn = str(cn_name or "").strip()
    if cn in TEAM_NAME_MAP:
        return TEAM_NAME_MAP[cn]
    for k, v in TEAM_NAME_MAP.items():
        if k in cn or (len(cn) >= 2 and cn in k):
            return v
    return ""


def _tokens(en_text: str) -> set[str]:
    parts = [p for p in norm_en(en_text).split() if p and p not in _NOISE_TOKENS]
    return set(parts) or set(norm_en(en_text).split())


def teams_match(cn_name: str, en_candidate: str) -> bool:
    en = cn_to_en(cn_name)
    cand = norm_en(en_candidate)
    if not en or not cand:
        return False
    en_n = norm_en(en)
    if en_n == cand or en_n in cand or cand in en_n:
        return True
    ta, tb = _tokens(en_n), _tokens(cand)
    return bool(ta and tb and (ta <= tb or tb <= ta))


def league_matches(jc_league: str, pin_league_name: str) -> bool:
    low = (pin_league_name or "").lower()
    if "女" not in (jc_league or "") and any(w in low for w in ("women", "femminile", "vrouwen", "reserves", "u21", "u23")):
        return False
    kws = LEAGUE_TO_PINNACLE_KEYWORDS.get(jc_league, [])
    if not kws:
        return True
    return any(k.lower() in low for k in kws)
