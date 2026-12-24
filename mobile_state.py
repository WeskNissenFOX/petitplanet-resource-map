# -*- coding: utf-8 -*-
"""Compact state builder for the mobile map (/mobile).

Converts raw live-latest.json (which carries long asset paths and fields only
the 3D desktop page needs) into pre-classified compact arrays, cached by file
signature so polling is O(1) and only re-runs when a new capture or codex update
lands. Standard library only.

Item array layout (shared with mobile_view.html ITEM_* constants):
  0 guid (str)          1 kind (str)        2 gx (float)     3 gy (float)
  4 name (str)          5 modelIdx (int|-1) 6 iconIdx (int|-1) 7 yaw (rad)
  8 flags (bitmask)     9 stars (0..4)     10 quality (str) 11 count (int)
 12 extra (str: mineral hp, reef letter, container contents summary)
Flags:
  1 = rainbow creature   2 = uncollected in codex   4 = new star tier unlocked
"""
import hashlib
import json
import math
import os
import re
import threading

CONTAINER_FURNITURE_RE = re.compile(r"(?:shengtai.*gang|shengtaiqiu|yugang|haixiantong|kunchongtong|yulong)", re.I)
ECOLOGY_BUILDING_RE = re.compile(r"(?:shengtaiwu)", re.I)
ITEM_CONTAINER_RE = re.compile(r"(?:haixiantong|kunchongtong|yulong)", re.I)
MUSHROOM_OVERRIDE_RE = {
    "50130_Scene_107mogu_banyuanxingjun": "30207_Item_209Zhongzi_banyuanxingjunjunzhong_b.png",
    "50131_Scene_107mogu_banqiuxingjun": "50131_Item_208MushroomRes_jinzhengu_b.png",
    "50132_Scene_107mogu_bianyuanxingjun": "30209_Item_209Zhongzi_bianpingxingjunjunzhong_b.png",
}
ICON_FILE_OVERRIDES = MUSHROOM_OVERRIDE_RE

HIDDEN_BY_DEFAULT = {"unknown", "mesh", "scene", "other"}
IGNORED_KINDS = {"unknown", "mesh", "scene", "other"}
DECORATION_KINDS = {"coral", "duckweed", "seaplant"}
CONTAINED_KINDS = {"fish", "insect", "beach", "shell", "creature"}
SNOWMAN_CONFIGS = {"30274", "30275", "30276", "30277"}
SNOWMAN_PARTS = {"30275", "30276", "30277"}
COLLECTIBLE_CONFIGS = {"10202", "25037", "25038", "30273", "10504", "10505"}
HIDDEN_ENTITY_CONFIGS = {"150032"}
HIDDEN_ENTITY_ASSETS = ("Wonder_150032Gugu",)

NAME_OVERRIDES = {
    "43080": "海螯虾", "43091": "普通黄道蟹", "50130": "香菇", "50131": "金针菇", "50132": "平菇",
    "80039": "格连商店", "80065": "格连商店", "80046": "友邻中心广场", "80047": "友邻中心", "20070": "星球树",
    "80005": "码头", "1450": "络米购物机", "2601": "魔发星河画框", "30274": "雪人", "30275": "雪人",
    "30276": "雪人", "30277": "雪人", "10202": "土包", "25037": "漂流星", "25038": "漂流星",
    "10261": "烹饪台", "10241": "制作台", "1101": "制作台", "30001": "石英矿", "30050": "贝壳",
    "30051": "珊瑚枝", "30106": "银杏木", "30107": "杉木", "30111": "热木", "30114": "仙人掌纤维",
    "30131": "流金石", "30136": "陨星矿石", "52070": "白冰凌花", "120180": "火龙果", "39000": "石英矿",
    "151001": "奇迹花车主播摊位", "151002": "奇迹花车主播摊位",
}
ASSET_NAME_OVERRIDES = {
    "50130_Scene_107mogu_banyuanxingjun": "香菇",
    "50131_Scene_107mogu_banqiuxingjun": "金针菇",
    "50132_Scene_107mogu_bianyuanxingjun": "平菇",
}
EXTRA_CONFIG_NAMES = {
    "10510": "胡途指路牌", "10517": "岛屿宝箱", "10518": "珍稀岛屿宝箱", "10504": "旅行漂流星",
    "10505": "星屿露珠（大）", "10702": "礼物台", "10703": "见面礼架", "30273": "雪球",
    "10202": "土包", "30104": "碎木", "30108": "原木", "30050": "贝壳", "30051": "珊瑚枝",
    "30106": "银杏木", "30107": "杉木", "30111": "热木", "30114": "仙人掌纤维", "30131": "流金石",
    "30136": "陨星矿石", "52070": "白冰凌花", "120180": "火龙果",
    "1766": "生态缸", "1816": "小型生态鱼缸", "1817": "中型生态鱼缸", "1818": "大型生态鱼缸",
    "1819": "小型生态昆虫缸", "1820": "中型生态昆虫缸", "1821": "大型生态昆虫缸",
    "1822": "小型生态赶海缸", "1823": "大型生态赶海缸",
}
CROP_FAMILIES = [
    ("juanxincai", "卷心菜"), ("huolongguo", "火龙果"), ("baixiangguo", "百香果"), ("xiaomai", "小麦"),
    ("tiangua", "甜瓜"), ("huluobo", "胡萝卜"), ("huanggua", "黄瓜"), ("caomei", "草莓"),
    ("shuidao", "水稻"), ("lajiao", "辣椒"), ("lanmei", "蓝莓"), ("fanqie", "番茄"),
    ("tudou", "土豆"), ("boluo", "菠萝"), ("yumi", "玉米"), ("dasuan", "大蒜"),
    ("qiezi", "茄子"), ("kuwei", "枯萎"),
]
CROP_PLANT_VARIANTS = [("shouruo", "瘦弱"), ("yiban", ""), ("yixing", "奇异"), ("juxing", "丰硕"), ("teji", "奇特")]
CREATURE_QUALITY = {"44107": "gold"}
KIND_LABEL = {
    "tree": "树木", "bush": "灌木", "grass": "草丛", "flower": "花卉", "crop": "农作物",
    "mushroom": "菌类", "seaplant": "海生植物", "coral": "海底珊瑚", "duckweed": "浮水植物",
    "reef": "大礁石", "reefhole": "礁石洞", "shell": "贝壳", "mineral": "矿物", "item": "物品",
    "collectible": "收集物", "facility": "设施", "fish": "鱼类", "insect": "昆虫", "beach": "海滩生物",
    "creature": "其他生物", "building": "建筑", "furniture": "家具", "chest": "箱子",
    "gameplay": "玩法设施", "boat": "船只", "npc": "NPC/角色", "otherplayer": "其他玩家",
    "scene": "场景", "mesh": "模型", "other": "其他", "unknown": "未知", "player": "玩家",
}
# Kinds where we prefer the baked model-angle sprite over the flat icon.
MODEL_SPRITE_KINDS = {"tree", "bush", "flower", "crop", "building", "furniture", "facility", "gameplay", "boat", "reef"}


def _num(v, default=0.0):
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _cfg(e):
    c = e.get("config_id", "")
    if c is None:
        return ""
    if isinstance(c, float) and c.is_integer():
        return str(int(c))
    return str(c)


def asset_stem(a):
    b = str(a or "").split("/")[-1]
    b = re.sub(r"\.prefab.*$", "", b, flags=re.I)
    b = re.sub(r"_(s|b)$", "", b, flags=re.I)
    return b


def is_snowman(e):
    a = str(e.get("asset_path") or "")
    cfg = _cfg(e)
    return cfg in SNOWMAN_CONFIGS or cfg in SNOWMAN_PARTS or bool(re.search(r"xuerentou|xuerenshen|xuerenshou", a, re.I))


def is_collectible(e):
    cfg = _cfg(e)
    if cfg in COLLECTIBLE_CONFIGS:
        return True
    a = str(e.get("asset_path") or "").lower()
    return "piaoliuxiang" in a or "/8_shell/" in a


def is_soil_pile(e):
    return _cfg(e) == "10202" or "tubao" in str(e.get("asset_path") or "").lower()


def is_item_container(e):
    return bool(ITEM_CONTAINER_RE.search(str(e.get("asset_path") or "")))


def is_hidden_entity(e):
    if _cfg(e) in HIDDEN_ENTITY_CONFIGS:
        return True
    a = str(e.get("asset_path") or "")
    if a == "Avatar/GoodAvatar" and str(e.get("guid") or "").startswith("345876"):
        return True
    return any(x in a for x in HIDDEN_ENTITY_ASSETS)


def is_origin_ghost(e):
    w = e.get("world_xyz")
    if not w or len(w) < 3:
        return False
    if abs(_num(w[0])) >= 3 or abs(_num(w[1])) >= 3 or abs(_num(w[2])) >= 3:
        return False
    return _num(e.get("guid")) >= 1e15


def is_station_helper(e):
    a = str(e.get("asset_path") or "")
    cfg = _cfg(e)
    return (
        a.endswith("Car_Dock")
        or "GameplayEntity_Station_management" in a
        or "Station_stationsignboard" in a
        or "Station_seasonentry" in a
        or "StarMessage_seasonentry" in a
        or "Station_liwutai" in a
        or "Station_jianmianlijia" in a
        or cfg in ("150363", "20025")
        or "1502bigua_shiheyigongjujia" in a
        or "xiaofenbobodanhao" in a
    )


def kind_of(e):
    a = str(e.get("asset_path") or "")
    c = str(e.get("category") or "")
    al = a.lower()
    if is_snowman(e):
        return "facility"
    if is_collectible(e):
        return "collectible"
    if "/creature/3_fish/" in al or "/Creature/3_Fish/" in a:
        return "fish"
    if "/creature/4_insect/" in al or "/Creature/4_Insect/" in a:
        return "insect"
    if "/creature/2_biobeach/" in al or "/Creature/2_BioBeach/" in a:
        return "beach"
    if "/Creature/" in a:
        return "creature"
    if "/6_Ore/" in a or "tubao" in al:
        return "mineral"
    if "/Item/" in a or "/98_Tools/" in a:
        return "item"
    if "/1_Tree/" in a:
        return "tree"
    if "/2_Bush/" in a:
        return "bush"
    if "/3_Flower/" in a:
        return "flower"
    if "/4_Grass/" in a:
        return "grass"
    if "/11_Crop/" in a:
        return "crop"
    if "/7_Mushroom/" in a:
        return "mushroom"
    if "/8_Shell/" in a or "/8_shell/" in al:
        return "collectible"
    if "/12_Reef/" in a:
        return "reef"
    if "/13_Seaplants/" in a:
        return "coral" if "haidishanhu" in al else "seaplant"
    if "/5_DuckWeed/" in a:
        return "duckweed"
    if "/9_Building/" in a:
        return "building"
    if "/Furniture/" in a:
        return "furniture"
    if "/GameplayEntity/8_StarSea/Car/" in a:
        return "boat"
    if "/GameplayEntity/" in a:
        return "gameplay"
    if a.startswith("Avatar/GoodAvatar"):
        return "otherplayer"
    if "/Avatar/" in a or "/Character/" in a:
        return "npc"
    if a.startswith("Scene/"):
        return "scene"
    if a.startswith("Mesh/"):
        return "mesh"
    # Desktop falls back to category when the legend knows that label.
    known_cats = {
        "tree", "bush", "grass", "flower", "crop", "mushroom", "seaplant", "coral", "duckweed",
        "reef", "shell", "mineral", "item", "collectible", "facility", "fish", "insect", "beach",
        "creature", "building", "furniture", "chest", "gameplay", "boat", "npc", "otherplayer",
    }
    return c if c in known_cats else "other"


def _fnv1a(s):
    h = 2166136261
    for ch in s:
        h ^= ord(ch) & 0xFF if ord(ch) <= 0xFF else (ord(ch) & 0xFF)
        h = (h * 16777619) & 0xFFFFFFFF
        # JS charCodeAt is UTF-16 code unit; approximate ASCII keys accurately (config/asset ASCII).
    return h


def _js_hash(s):
    # Match JS Math.imul(h ^ charCodeAt(i), 16777619) on UTF-16 code units.
    h = 2166136261
    b = s.encode("utf-16-le", "replace")
    for i in range(0, len(b), 2):
        cu = b[i] | (b[i + 1] << 8)
        h ^= cu
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _pick(e, arr):
    s = f"{_cfg(e) or ''}|{e.get('asset_path') or ''}"
    return arr[_js_hash(s) % len(arr)]


def site_model_key(e, kind, site_map):
    if kind in ("player", "otherplayer"):
        return "custom/player-cap"
    if kind == "npc":
        return "custom/npc-cap"
    if is_soil_pile(e):
        return "custom/soilpile"
    if kind in ("item", "collectible"):
        return ""
    cfg = _cfg(e) or "0"
    a_orig = str(e.get("asset_path") or "")
    if cfg == "80051":
        return "custom/youlin-plaza"
    if cfg == "39001":
        return "custom/ore-iron"
    if cfg == "39000":
        return "custom/ore-quartz"
    if cfg in ("151001", "151002") or "saijitanwei" in a_orig.lower():
        return "custom/flower-stall"
    by_cfg = site_map.get("byConfig") or {}
    by_token = site_map.get("byToken") or []
    hit = by_cfg.get(cfg)
    if hit:
        return hit
    a = a_orig.lower()
    for pair in by_token:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and pair[0] in a:
            return pair[1]
    asset = a
    if kind in ("furniture", "gameplay"):
        if kind == "furniture" and re.search(r"zhalan|weilan|langan|qiang|fence|rail|栅栏|栏杆", asset):
            return "custom/mc-fence"
        return "custom/mc-chest"
    if kind == "tree":
        return _pick(e, ["tree/tree-fir.model.json", "tree/tree-flame.model.json", "tree/tree-baobab.model.json", "tree/tree-ginkgo.model.json"])
    if kind == "bush":
        return _pick(e, ["flora/shrub", "flora/plant-agave"])
    if kind == "flower":
        return _pick(e, ["flora/flower-adonis.model.json", "flora/flower-agapanthus.model.json", "flora/flower-amaryllis.model.json"])
    if kind == "grass":
        return "custom/grass-tuft"
    if kind == "crop":
        return _pick(e, ["crop/caomei01", "crop/boluo01", "crop/baixiangguo01", "crop/dasuan01"])
    if kind == "mushroom":
        return ""
    if kind == "building":
        return _pick(e, ["building/building-bamboo-cabin.model.json", "building/building-forest-cabin.model.json", "building/building-peach-cabin.model.json"])
    if kind == "gameplay":
        return "custom/furn-cabinet"
    if "/furniture/" in asset:
        if re.search(r"zhalan|weilan|qiang|langan", asset):
            return "custom/furn-fence"
        if re.search(r"yugang|shengtai|haigang|kunchonggang", asset):
            return "custom/furn-tank"
        if re.search(r"zhuozi|zhuo", asset):
            return "custom/furn-table"
        if re.search(r"zuoyi|changdeng|changyi|yueliangyi|shuangrenyi|qiuchangtibuxi|juhuayi|bench", asset):
            return "custom/furn-chair"
        if re.search(r"zhaoming|deng", asset):
            return "custom/furn-lamp"
        if re.search(r"penzai|caocong|luwei|fenggun|jiashan|hua", asset):
            return "custom/furn-plant"
        if re.search(r"zhaopai|lupai|xinxipai|xiangan", asset):
            return "custom/furn-sign"
        if re.search(r"pudi|ditan", asset):
            return "custom/furn-rug"
        if "shadui" in asset:
            return "custom/furn-mound"
        if "wanou" in asset:
            return "custom/furn-doll"
        return "custom/furn-cabinet"
    return ""


def icon_file_of(e, kind, icon_manifest):
    a = str(e.get("asset_path") or "")
    if is_item_container(e):
        return ""
    by_cfg = icon_manifest.get("by_config") or {}
    by_stem = icon_manifest.get("by_stem") or {}
    cfg = _cfg(e)
    stem = asset_stem(a)
    fn = (cfg and cfg != "0" and by_cfg.get(cfg)) or by_stem.get(stem) or ICON_FILE_OVERRIDES.get(stem) or ""
    if not fn:
        custom = icon_manifest.get("custom") or {}
        cv = custom.get(cfg)
        if isinstance(cv, dict) and cv.get("file"):
            fn = cv["file"]
    return fn if isinstance(fn, str) else ""


def _crop_name(a):
    t = a.lower()
    tail = t.split("11_crop_")[-1] if "11_crop_" in t else (t.split("11crop_")[-1] if "11crop_" in t else t.split("11crop")[-1])
    tail = re.sub(r"_+$", "", re.sub(r"_\d+$", "", tail.split(".prefab")[0]))
    variant = ""
    for k, cn in CROP_PLANT_VARIANTS:
        if k in tail:
            variant = cn
            break
    for fam, fc in CROP_FAMILIES:
        if fam in tail:
            return f"{variant}{fc}植株"
    return ""


def name_of(e, kind, names_ctx, player_name=None):
    a = str(e.get("asset_path") or "")
    cfg = _cfg(e)
    if is_item_container(e):
        al = a.lower()
        if "haixiantong" in al:
            return "海鲜桶"
        if "kunchongtong" in al:
            return "昆虫桶"
        if "yulong" in al:
            return "鱼篓"
    if kind == "crop":
        cn = _crop_name(a)
        if cn:
            return cn
    if kind == "otherplayer":
        return player_name or "玩家"
    if kind == "boat":
        return "船只"
    if kind == "reef":
        return "礁石洞"
    if is_snowman(e):
        return "雪人"
    if cfg in NAME_OVERRIDES:
        return NAME_OVERRIDES[cfg]
    stem = asset_stem(a)
    if stem in ASSET_NAME_OVERRIDES:
        return ASSET_NAME_OVERRIDES[stem]
    if "gelianshangdian" in a.lower():
        return "格连商店"
    official_cfg = names_ctx["official_cfg"].get(cfg, "") if (cfg and cfg != "0") else ""
    official_stem = names_ctx["official_stem"].get(stem, "")
    cfg_name = names_ctx["names_cfg"].get(cfg, "") if (cfg and cfg != "0") else ""
    n = (
        official_cfg
        or official_stem
        or names_ctx["names"].get(a, "")
        or EXTRA_CONFIG_NAMES.get(cfg, "")
        or cfg_name
        or ""
    )
    if not n and kind == "gameplay":
        if "liwutai" in a:
            n = "礼物台"
        elif "jianmianlijia" in a:
            n = "见面礼架"
        elif "pengrentai" in a:
            n = "烹饪台"
    if not n and kind == "fish":
        if "smallshadow" in a:
            n = "小鱼影"
        elif "mediumshadow" in a:
            n = "中鱼影"
        elif "bigshadow" in a:
            n = "大鱼影"
    return n or KIND_LABEL.get(kind, "未知")


def name_for_config(cfg, kind_hint, names_ctx):
    cfg = str(cfg or "")
    official = names_ctx["official_cfg"].get(cfg, "") if cfg and cfg != "0" else ""
    return official or EXTRA_CONFIG_NAMES.get(cfg, "") or names_ctx["names_cfg"].get(cfg, "") or KIND_LABEL.get(kind_hint, "生物")


def entity_yaw(e):
    q = e.get("rotation_xyzw")
    if not q or len(q) < 4:
        return 0.0
    x, y, z, w = (_num(q[i]) for i in range(4))
    return math.atan2(2 * (w * y + x * z), 1 - 2 * (y * y + x * x))


def star_from_scale(v):
    sz = _num(v)
    if sz <= 0:
        return 0
    if sz >= 90:
        return 3
    if sz >= 30:
        return 2
    return 1


def fish_star(fg):
    st = fg.get("star")
    if st is not None:
        n = round(_num(st))
        if n > 0:
            return max(1, min(4, int(n)))
    return star_from_scale(fg.get("size_scale"))


def star_count(e, fish_info=None):
    if fish_info:
        return fish_star(fish_info)
    if e.get("virtual") and e.get("virtual_stars") is not None:
        return max(1, min(4, int(round(_num(e.get("virtual_stars")) or 1))))
    a = str(e.get("asset_path") or "")
    if re.search(r"shadow", a, re.I):
        return 0
    return star_from_scale(e.get("size_scale", e.get("sizeScale")))


def bio_is_rainbow(e, kind, fish_info=None):
    if fish_info and fish_info.get("fish_config"):
        return bool(fish_info.get("rainbow") or _num(fish_info.get("color_id")) > 0)
    if _num(e.get("color_id", e.get("colorId", 0))) > 0:
        return True
    if e.get("quality") in ("rainbow", "彩") or e.get("is_iridescent"):
        return True
    if fish_info and (fish_info.get("rainbow") or _num(fish_info.get("color_id")) > 0):
        return True
    return False


def bio_quality(e, kind, name, fish_info, quality_cfg, quality_name):
    if fish_info and fish_info.get("fish_config"):
        cfg = str(fish_info["fish_config"])
        qn = quality_name.get(name)
        qn_q = qn.get("quality") if isinstance(qn, dict) else ""
        return quality_cfg.get(cfg) or qn_q or ("gold" if fish_info.get("is_fish_king") else "white")
    a = str(e.get("asset_path") or "")
    if re.search(r"shadow", a, re.I):
        return ""
    if e.get("quality") in ("gold", "purple", "white"):
        return e["quality"]
    cfg = _cfg(e)
    if cfg and cfg != "0" and quality_cfg.get(cfg):
        return quality_cfg[cfg]
    site = quality_name.get(name)
    if isinstance(site, dict) and site.get("quality"):
        return site["quality"]
    if cfg in CREATURE_QUALITY:
        return CREATURE_QUALITY[cfg]
    if e.get("is_fish_king"):
        return "gold"
    al = a.lower()
    if "specialshadow" in al:
        return "gold"
    lvl = _num(e.get("level"))
    if lvl >= 5:
        return "gold"
    if lvl >= 4:
        return "purple"
    return "white"


def is_bio_kind(kind):
    return kind in ("fish", "insect", "beach", "shell", "creature")


def bio_type_of(kind):
    if kind == "insect":
        return "insect"
    if kind in ("beach", "shell", "creature"):
        return "coast"
    if kind == "fish":
        return "fish"
    return ""


class MobileStateBuilder:
    """Caches auxiliary tables and the latest compact payload by mtime/size."""

    def __init__(self, state_dir, icons_dir, map_assets_dir):
        self.state_dir = state_dir
        self.icons_dir = icons_dir
        self.map_assets_dir = map_assets_dir
        self.lock = threading.Lock()
        self._table_cache = {}
        self._model_cache = {}  # id-> kind or asset key cache
        self._cached_sig = None
        self._cached_result = None  # (version, raw_bytes, gzip_bytes)
        self._head_cache = None
        self._terrain_etag = None

    def _read_json_cached(self, path, default):
        try:
            st = os.stat(path)
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            return default
        ent = self._table_cache.get(path)
        if ent and ent[0] == sig:
            return ent[1]
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
        except (OSError, ValueError):
            return default
        self._table_cache[path] = (sig, obj)
        return obj

    def _aux_paths(self):
        return {
            "live": os.path.join(self.state_dir, "live-latest.json"),
            "terrain": os.path.join(self.state_dir, "terrain.json"),
            "names": os.path.join(self.state_dir, "terrain_names.json"),
            "stars": os.path.join(self.state_dir, "star_map.json"),
            "qcfg": os.path.join(self.state_dir, "quality_by_config.json"),
            "qname": os.path.join(self.state_dir, "quality_by_name.json"),
            "icon_manifest": os.path.join(self.icons_dir, "manifest.json"),
            "site_map": os.path.join(self.map_assets_dir, "site-map.json"),
            "atlas": os.path.join(self.map_assets_dir, "mobile-atlas", "manifest.json"),
        }

    @staticmethod
    def _sig_for(paths):
        parts = []
        for k in sorted(paths):
            try:
                st = os.stat(paths[k])
                parts.append(f"{k}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                parts.append(f"{k}:0:0")
        return "|".join(parts)

    def compute_version(self):
        sig = self._sig_for(self._aux_paths())
        return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:14]

    def terrain_signature(self):
        p = os.path.join(self.state_dir, "terrain.json")
        try:
            st = os.stat(p)
            return f"{st.st_size:x}-{st.st_mtime_ns:x}"
        except OSError:
            return "0-0"

    def _status_compact(self, st):
        return {
            "capturing": bool(st.get("capturing")),
            "last_capture": st.get("last_capture"),
            "last_error": st.get("last_error"),
            "auto_on": bool(st.get("auto_on")),
            "auto_interval": st.get("auto_interval"),
            "monitoring": bool(st.get("monitoring")),
        }

    def get_payload_bytes(self, status_provider):
        # Status fields (busy / last_error) change independently of live file mtime;
        # refresh head metadata on every poll even when payload body is cached.
        sig = self._sig_for(self._aux_paths())
        with self.lock:
            if self._cached_sig == sig and self._cached_result is not None:
                version, raw = self._cached_result
            else:
                payload = self._build(status_provider)
                raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                version = payload["version"]
                self._cached_sig = sig
                self._cached_result = (version, raw)
            head = dict(self._head_cache or {})
            if head and head.get("status") is not None:
                head["status"] = self._status_compact(status_provider())
        return version, raw, head

    def get_terrain_bytes(self):
        """Compact terrain payload for mobile (drops base64 background image and name tables)."""
        p = os.path.join(self.state_dir, "terrain.json")
        try:
            st = os.stat(p)
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            return None, None
        ent = self._table_cache.get("__mobile_terrain__")
        if ent and ent[0] == sig:
            return ent[1], ent[2]
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            return None, None
        ident_path = os.path.join(self.state_dir, "terrain_identity.json")
        ident = self._read_json_cached(ident_path, {})
        if ident:
            meta["map_id"] = "%s|%s" % (ident.get("core", ""), ident.get("player_guid", ""))
        keys = (
            "grid_region", "grid_types_b64", "grid_heights_b64", "grid_levels_b64",
            "grid_material_b64", "grid_overlay_b64", "height_scale_m", "island_bounds",
            "terrain_id", "map_id", "max_height",
        )
        compact = {k: meta[k] for k in keys if k in meta and meta[k] is not None}
        compact["tsig"] = f"{sig[0]:x}-{sig[1]:x}"
        import gzip
        raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=5, mtime=0)
        etag = f'"{sig[0]:x}-{sig[1]:x}-mt"'
        self._table_cache["__mobile_terrain__"] = (sig, raw, gz)
        self._terrain_etag = etag
        return raw, gz

    def _build(self, status_provider):
        paths = self._aux_paths()
        version = self.compute_version()
        names_t = self._read_json_cached(paths["names"], {})
        terrain_meta = self._read_json_cached(paths["terrain"], {})
        names_ctx = {
            "names": {**(names_t.get("names") or {}), **(terrain_meta.get("names") or {})},
            "names_cfg": {
                **(names_t.get("names_by_config") or {}),
                **(terrain_meta.get("names_by_config") or {}),
            },
            "official_cfg": {
                **(names_t.get("official_names_by_config") or {}),
                **(terrain_meta.get("official_names_by_config") or {}),
            },
            "official_stem": {
                **(names_t.get("official_names_by_stem") or {}),
                **(terrain_meta.get("official_names_by_stem") or {}),
            },
        }
        star_map = self._read_json_cached(paths["stars"], {}) or {}
        quality_cfg = self._read_json_cached(paths["qcfg"], {}) or {}
        quality_name = self._read_json_cached(paths["qname"], {}) or {}
        icon_manifest = self._read_json_cached(paths["icon_manifest"], {}) or {}
        site_map = self._read_json_cached(paths["site_map"], {}) or {}
        atlas_manifest = self._read_json_cached(paths["atlas"], {}) or {}

        model_idx_by_key = {}
        for i, m in enumerate(atlas_manifest.get("models") or []):
            if m and m[0]:
                model_idx_by_key[m[0]] = i
        icon_idx_by_file = {}
        for i, ent in enumerate(atlas_manifest.get("icons") or []):
            if ent and ent[0]:
                icon_idx_by_file[ent[0]] = i
        atlas_ver = atlas_manifest.get("version") or "0"

        data = self._read_json_cached(paths["live"], None)
        st = status_provider()
        compact_status = self._status_compact(st)

        base = {
            "version": version,
            "atlas": atlas_ver,
            "terrainVersion": self.terrain_signature(),
            "status": compact_status,
            "hasLive": bool(data),
            "capturedAt": (data or {}).get("captured_at"),
            "frame": (data or {}).get("frame"),
            "items": [],
            "player": None,
            "kinds": {},
            "bioCount": 0,
            "visibleCount": 0,
        }
        if not data:
            self._head_cache = {
                "version": base["version"],
                "atlas": base["atlas"],
                "terrainVersion": base["terrainVersion"],
                "status": base["status"],
                "hasLive": False,
                "capturedAt": None,
                "frame": None,
            }
            return base

        entities = data.get("entities") or []
        players_dir = data.get("players") or {}
        fish_groups = data.get("fish_groups") or []
        p_local = data.get("player") or {}
        local_guid = str(p_local.get("guid")) if p_local.get("guid") is not None else None

        if p_local.get("grid_xy"):
            base["player"] = {
                "grid_xy": [_round2(p_local["grid_xy"][0]), _round2(p_local["grid_xy"][1])],
                "nickname": p_local.get("nickname") or "我",
                "stamina": p_local.get("stamina"),
                "max_stamina": p_local.get("max_stamina"),
            }

        # Fish group lookup by shadow guid.
        fish_by_guid = {}
        for fg in fish_groups:
            for g in (fg.get("shadow_guids") or []):
                fish_by_guid[str(g)] = fg

        # Containers & contained creatures (port of desktop computeContained).
        containers = []
        for e in entities:
            gxy = e.get("grid_xy")
            if not gxy:
                continue
            k = kind_of(e)
            a = str(e.get("asset_path") or "")
            if k in ("furniture", "item") and CONTAINER_FURNITURE_RE.search(a):
                containers.append((e, 1.0))
            elif k == "building" and ECOLOGY_BUILDING_RE.search(a):
                containers.append((e, 2.5))

        contained_guids = set()
        contents_by_guid = {}
        if containers:
            # Spatial buckets on 4-unit cells keep container matching O(n).
            buckets = {}
            for c, r in containers:
                cx, cy = _num(c["grid_xy"][0]), _num(c["grid_xy"][1])
                for bx in range(int(math.floor(cx - r) // 4), int(math.floor(cx + r) // 4) + 1):
                    for by in range(int(math.floor(cy - r) // 4), int(math.floor(cy + r) // 4) + 1):
                        buckets.setdefault((bx, by), []).append((c, r))
            for e in entities:
                gxy = e.get("grid_xy")
                k = kind_of(e)
                if not gxy or k not in CONTAINED_KINDS:
                    continue
                ex, ey = _num(gxy[0]), _num(gxy[1])
                best = None
                bd = float("inf")
                for c, r in buckets.get((int(math.floor(ex // 4)), int(math.floor(ey // 4))), []):
                    dx = ex - _num(c["grid_xy"][0])
                    dy = ey - _num(c["grid_xy"][1])
                    d2 = dx * dx + dy * dy
                    if d2 <= r * r and d2 < bd:
                        bd = d2
                        best = c
                if best is not None:
                    eg = e.get("guid")
                    contained_guids.add(eg)
                    contents_by_guid.setdefault(best.get("guid"), []).append(e)

        by_guid = {}
        for e in entities:
            g = e.get("guid")
            if g is not None:
                by_guid[str(g)] = e

        items = []
        consumed_guids = set()
        kinds_count = {}
        bio_count = 0

        def _player_label(guid):
            info = players_dir.get(str(guid)) or {}
            return info.get("nickname") or (f"UID {info['uid']}" if info.get("uid") else "玩家")

        def _resolve_model_and_icon(e, kind, eff_cfg=None):
            # Build a shallow proxy only when overriding config (fish species icon).
            if eff_cfg is not None:
                proxy = {"config_id": eff_cfg, "asset_path": "", "category": e.get("category")}
                # Model lookup only makes sense with real asset path; bio icons win for fish.
                icon_fn = icon_file_of({"config_id": eff_cfg, "asset_path": "", "category": None}, kind, icon_manifest)
                return -1, icon_idx_by_file.get(icon_fn, -1)
            mk = site_model_key(e, kind, site_map)
            mi = -1
            if mk and mk in model_idx_by_key and kind in MODEL_SPRITE_KINDS:
                mi = model_idx_by_key[mk]
            icon_fn = icon_file_of(e, kind, icon_manifest)
            ii = icon_idx_by_file.get(icon_fn, -1) if icon_fn else -1
            return mi, ii

        def _append_entity(e, gx, gy, forced_count=None, letter="", finfo_override=None):
            nonlocal bio_count
            kind = kind_of(e)
            guid = str(e.get("guid", ""))
            finfo = finfo_override if finfo_override is not None else fish_by_guid.get(guid)
            cfg_override = None
            if finfo and finfo.get("fish_config"):
                cfg_override = str(finfo["fish_config"])
            if cfg_override and kind == "fish":
                name = name_for_config(cfg_override, "fish", names_ctx)
            else:
                name = name_of(e, kind, names_ctx, _player_label(guid) if kind == "otherplayer" else None)

            # Model + icon resolution.
            if cfg_override is not None and kind == "fish":
                icon_fn = icon_file_of({"config_id": cfg_override, "asset_path": ""}, kind, icon_manifest)
                mi = -1
                ii = icon_idx_by_file.get(icon_fn, -1) if icon_fn else -1
            else:
                mk = site_model_key(e, kind, site_map)
                mi = model_idx_by_key.get(mk, -1) if (mk and kind in MODEL_SPRITE_KINDS) else -1
                icon_fn = icon_file_of(e, kind, icon_manifest)
                ii = icon_idx_by_file.get(icon_fn, -1) if icon_fn else -1

            flags = 0
            stars = 0
            quality = ""
            if is_bio_kind(kind):
                bio_count += 1
                eff_for_q = e if not cfg_override else {**e, "config_id": cfg_override}
                rainbow = bio_is_rainbow(eff_for_q, kind, finfo)
                quality = bio_quality(eff_for_q, kind, name, finfo, quality_cfg, quality_name)
                stars = star_count(eff_for_q, finfo)
                if rainbow:
                    flags |= 1
                # Codex uncollected / new star check.
                star_key_cfg = cfg_override or (_cfg(e) if _cfg(e) != "0" else "")
                if kind == "fish" and not star_key_cfg and finfo and finfo.get("fish_config"):
                    star_key_cfg = str(finfo["fish_config"])
                is_virtual = bool(e.get("virtual"))
                if star_map:
                    unlocked_max = int(_num(star_map.get(star_key_cfg))) if star_key_cfg else 0
                    uncollected = False
                    if e.get("virtual") and e.get("virtual_uncollected") is not None:
                        uncollected = bool(e.get("virtual_uncollected"))
                    elif kind in ("fish", "insect", "beach", "creature"):
                        uncollected = not (unlocked_max > 0)
                    if uncollected:
                        flags |= 2
                    if (
                        not is_virtual
                        and not rainbow
                        and kind in ("fish", "insect", "beach", "creature")
                        and 0 < unlocked_max < 3
                        and 0 < stars <= 3
                        and stars > unlocked_max
                    ):
                        flags |= 4

            # Extra text for detail card / labels.
            extra = letter
            if kind == "mineral":
                hp = e.get("hp")
                if hp is not None:
                    max_hp = max(5, _num(e.get("max_hp")) or 5, _num(hp))
                    hp_s = int(hp) if float(hp).is_integer() else round(hp, 1)
                    mx_s = int(max_hp) if float(max_hp).is_integer() else round(max_hp, 1)
                    extra = f"{hp_s}/{mx_s}"
            if e.get("guid") in contents_by_guid:
                cn = [name_of(x, kind_of(x), names_ctx) for x in contents_by_guid[e.get("guid")][:8]]
                total = len(contents_by_guid[e.get("guid")])
                extra = ("内含：" + "、".join(cn) + (f" 等{total}只" if total > len(cn) else ""))
            elif letter and kind == "reef":
                extra = letter

            cnt = forced_count if forced_count is not None else max(1, int(_num(e.get("count"), 1) or 1))
            items.append([
                guid, kind, _round2(gx), _round2(gy), name, int(mi), int(ii),
                round(entity_yaw(e), 3), flags, stars, quality, cnt, extra,
            ])
            kinds_count[kind] = kinds_count.get(kind, 0) + 1

        # 1) Fish groups -> one item per logical fish group.
        for fg in fish_groups:
            sguids = [str(g) for g in (fg.get("shadow_guids") or [])]
            present = [by_guid[g] for g in sguids if g in by_guid]
            for g in sguids:
                consumed_guids.add(g)
            if not present:
                continue
            rep = present[0]
            if rep.get("grid_xy"):
                gx, gy = _num(rep["grid_xy"][0]), _num(rep["grid_xy"][1])
            else:
                sg = fg.get("shadow_grid") or [0, 0]
                gx, gy = _num(sg[0]), _num(sg[1])
            _append_entity(rep, gx, gy, forced_count=1, finfo_override=fg)

        # 2) Remaining entities (non-fish-group fish shadows merged by grid class key).
        shadow_buckets = {}
        reef_list = []
        reef_groups = []
        for e in entities:
            g = e.get("guid")
            gs = str(g) if g is not None else ""
            if gs in consumed_guids:
                continue
            if g in contained_guids or g == p_local.get("guid"):
                continue
            gxy = e.get("grid_xy")
            if not gxy:
                continue
            if is_hidden_entity(e) or is_origin_ghost(e) or is_station_helper(e):
                continue
            kind = kind_of(e)
            if kind in IGNORED_KINDS or kind in DECORATION_KINDS:
                continue
            gx, gy = _num(gxy[0]), _num(gxy[1])
            if kind == "fish":
                a = str(e.get("asset_path") or "").lower()
                if "shadow" in a:
                    cls = "big" if ("bigshadow" in a or "_big" in a) else ("small" if "smallshadow" in a else "medium")
                    key = f"{cls}|{gx:.2f}|{gy:.2f}"
                    b = shadow_buckets.get(key)
                    if b is None:
                        shadow_buckets[key] = [e, gx, gy]
                    # Merge duplicate school shadows into first; count remains 1 shadow.
                    continue
            if kind == "reef":
                # Complete-linkage style clustering (simple centroid merge within 5 cells).
                placed = False
                for grp in reef_groups:
                    if all(
                        math.hypot(_num(x["grid_xy"][0]) - gx, _num(x["grid_xy"][1]) - gy) <= 5.0
                        for x in grp["holes"]
                    ):
                        grp["holes"].append(e)
                        placed = True
                        break
                if not placed:
                    reef_groups.append({"holes": [e]})
                reef_list.append(e)
                continue
            _append_entity(e, gx, gy, forced_count=1)

        for e, gx, gy in shadow_buckets.values():
            _append_entity(e, gx, gy, forced_count=1)

        reef_groups.sort(key=lambda grp: (-sum(_num(h["grid_xy"][1]) for h in grp["holes"]) / len(grp["holes"]), grp["holes"][0]["grid_xy"][0]))
        for gi, grp in enumerate(reef_groups):
            holes = grp["holes"]
            cx = sum(_num(h["grid_xy"][0]) for h in holes) / len(holes)
            cy = sum(_num(h["grid_xy"][1]) for h in holes) / len(holes)
            label = chr(65 + (gi % 26))
            rep = dict(holes[0])
            rep["asset_path"] = rep.get("asset_path") or ""
            # Store reef group directly with count = hole count and letter label.
            icon_fn = icon_file_of(rep, "reef", icon_manifest)
            ii = icon_idx_by_file.get(icon_fn, -1) if icon_fn else -1
            items.append([
                str(rep.get("guid", "")), "reef", _round2(cx), _round2(cy),
                f"礁石群 {label}", -1, ii, 0.0, 0, 0, "", len(holes), label,
            ])
            kinds_count["reef"] = kinds_count.get("reef", 0) + 1

        base["items"] = items
        base["kinds"] = kinds_count
        base["bioCount"] = bio_count
        base["visibleCount"] = sum(kinds_count.values())
        self._head_cache = {
            "version": base["version"],
            "atlas": base["atlas"],
            "terrainVersion": base["terrainVersion"],
            "status": base["status"],
            "hasLive": base["hasLive"],
            "capturedAt": base["capturedAt"],
            "frame": base["frame"],
        }
        return base


def _round2(v):
    r = round(_num(v), 2)
    return int(r) if float(r).is_integer() else r
