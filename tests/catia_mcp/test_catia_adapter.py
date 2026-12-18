"""CATIA COM 适配层纯 Python 逻辑测试（不启动真实 CATIA）。"""

from __future__ import annotations

from types import SimpleNamespace

from catia_com_adapter import CatiaComAdapter


class FakeCollection:
    """模拟 CATIA 1 基 COM 集合（Count / Item）。"""

    def __init__(self, items=()):
        """保存元素列表。"""
        self.items = list(items)

    @property
    def Count(self) -> int:
        """返回集合元素数量。"""
        return len(self.items)

    def Item(self, index: int):
        """按 1 基索引返回元素。"""
        return self.items[index - 1]


class FakeHybridBody:
    """模拟几何图形集（HybridBody），可追加 HybridShape 并保持名称可写。"""

    def __init__(self, name: str, hybrid_shapes=()):
        """保存集合名称与内部特征列表。"""
        self.Name = name
        self.HybridShapes = FakeCollection(hybrid_shapes)

    def AppendHybridShape(self, shape) -> None:
        """把特征追加到该集合的 HybridShapes 中。"""
        self.HybridShapes.items.append(shape)


class FakeHybridBodies(FakeCollection):
    """模拟几何图形集集合，支持 Add 与嵌套子集合。"""

    def __init__(self, items=()):
        """初始化集合并允许子集自身不含 HybridBodies 属性。"""
        super().__init__(items)

    def Add(self):
        """新建名为空几何图形集并加入集合。"""
        created = FakeHybridBody("")
        self.items.append(created)
        return created


class FakeBody:
    """模拟 Part.Bodies 中的 Body，携带名称与内部 HybridShapes。"""

    def __init__(self, name: str, hybrid_shapes=()):
        """保存 Body 名称与其 HybridShapes 集合。"""
        self.Name = name
        self.HybridShapes = FakeCollection(hybrid_shapes)


class FakeHybridShape:
    """模拟曲面/混合特征对象，名称可读写。"""

    def __init__(self, name: str):
        """初始化特征名称。"""
        self.Name = name


class FakeFactory:
    """模拟 HybridShapeFactory，记录 AddNewOffset 参数。"""

    def __init__(self):
        """初始化调用记录。"""
        self.offset_calls: list[tuple[object, float, bool, float]] = []

    def AddNewOffset(self, reference, offset, orientation, precision):
        """记录参数并返回可命名的假偏置特征对象。"""
        self.offset_calls.append((reference, offset, orientation, precision))
        return FakeHybridShape("偏移")


class FakePart:
    """模拟 CATIA Part，暴露特征树、工厂与更新标记。"""

    def __init__(self, bodies=(), hybrid_bodies=()):
        """组装 Bodies、几何图形集、工厂与引用创建记录。"""
        self.Bodies = FakeCollection(bodies)
        self.HybridBodies = FakeHybridBodies(hybrid_bodies)
        self.HybridShapeFactory = FakeFactory()
        self.created_references: list[object] = []
        self.update_count = 0

    def CreateReferenceFromObject(self, obj):
        """记录并返回模拟 Reference。"""
        self.created_references.append(obj)
        return ("reference", obj)

    def Update(self) -> None:
        """记录部件更新调用次数。"""
        self.update_count += 1


def _document(part: FakePart):
    """包装假 Part 为带 Part 属性的假文档对象。"""
    return SimpleNamespace(Part=part)


def test_find_named_surfaces_resolves_body_name_to_inner_shape():
    """命中 Body 名称时解析为其内部 HybridShape，而非返回 Body 本身。"""
    inner_shape = FakeHybridShape("拉伸.1")
    part = FakePart(bodies=[FakeBody("A_Surface", [inner_shape])])
    adapter = CatiaComAdapter()

    matched = adapter.find_named_surfaces(_document(part), "A_Surface")

    assert matched == [inner_shape]


def test_find_named_surfaces_matches_shape_and_geometrical_set_shapes():
    """支持几何图形集内特征名与 Body 内特征名的精确匹配。"""
    set_shape = FakeHybridShape("B_Surface")
    inner_shape = FakeHybridShape("拉伸.1")
    part = FakePart(
        bodies=[FakeBody("A_Surface", [inner_shape])],
        hybrid_bodies=[FakeHybridBody("Geometrical Set.1", [set_shape])],
    )
    adapter = CatiaComAdapter()

    assert adapter.find_named_surfaces(_document(part), "B_Surface") == [set_shape]
    assert adapter.find_named_surfaces(_document(part), "拉伸.1") == [inner_shape]
    assert adapter.find_named_surfaces(_document(part), "missing") == []


def test_collect_surface_names_includes_body_and_shape_names():
    """候选名称包含 Body 名与全部 HybridShape 名并按字母排序去重。"""
    part = FakePart(
        bodies=[FakeBody("A_Surface", [FakeHybridShape("拉伸.1")])],
        hybrid_bodies=[FakeHybridBody("Set", [FakeHybridShape("B_Surface")])],
    )

    names = CatiaComAdapter().collect_surface_names(_document(part))

    assert names == sorted(["A_Surface", "拉伸.1", "B_Surface"])


def test_create_offset_surface_maps_signed_distance_to_orientation():
    """正距离使用默认方向 False，负距离用绝对值加反向 True。"""
    shape = FakeHybridShape("拉伸.1")
    part = FakePart(bodies=[FakeBody("A_Surface", [shape])])
    adapter = CatiaComAdapter()

    positive = adapter.create_offset_surface(_document(part), shape, "A_Surface", 5)
    negative = adapter.create_offset_surface(_document(part), shape, "A_Surface", -3.5)

    calls = part.HybridShapeFactory.offset_calls
    assert calls[0][1:] == (5.0, False, 0.0)
    assert calls[1][1:] == (3.5, True, 0.0)
    assert positive.Name == "A_Surface_Offset"
    assert negative.Name == "A_Surface_Offset"
    assert part.created_references == [shape, shape]
    assert part.update_count == 2
    offset_set = part.HybridBodies.Item(1)
    assert offset_set.Name == "CATIA_MCP_Offset"
    assert offset_set.HybridShapes.Count == 2
