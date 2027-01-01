# 复现 Prompt（v2.2 · 星灵构造体同题评测）

> 将下面的提示词完整发送给连接到 Blockbench Desktop MCP（`http://127.0.0.1:3801/bb-mcp`）的任意大模型客户端，即可在相同约束下复现本评测。输出路径请按你的本地目录自行替换。

```text
请严格按 v2.2 弹性精雕体素规范，通过 Blockbench MCP（risky_eval）制作并导出一个 3D 低模资产，完成后双视角截图自检。

【5 条工程技术底线（必须严格遵守）】
1. Formats.free，Project.box_uv = false（逐面 Per-Face UV），使用 allocTile(w, h) 自动货架排版，严禁 UV 重叠或越界；贴图尺寸为 256×256（2 的幂），未使用区域保持透明底（ctx.clearRect，不要铺不透明灰底），内嵌贴图（embed_textures: true）。
2. 严禁使用 Armature 骨骼蒙皮（armature: false，skins = 0），全程使用纯 Group 节点层级动画，动态部位独立成 Group。
3. 绝对世界坐标铁律：Blockbench 中所有 Cube.from/to 和所有 Group.origin 均为绝对世界坐标！严禁把子组 origin 写成相对父组的偏移增量；非武器模型任何 Group.origin[1] 不得为负；正面统一朝 +Z（逐面 UV 中 south = +Z 正面，north = -Z 背面）。
4. risky_eval 代码严禁出现任何注释（// 或 /* */）和 console.*，外层使用 (async () => { ... })()。
5. 动画与导出：必含小写 idle / run / attack / hit / die 五套动画（attack 时长 0.32~0.42s），自动在 idle t=0 给所有动态 Group 通道补上 [0, 0, 0] 复位关键帧，attack / hit 尾帧回正（仅 die 保持倒地）。体积预算 ≤ 200 KB（推荐 100~150 KB）。
   导出参数：{ armature: false, animations: true, embed_textures: true, encoding: 'binary', scale: 16 }
   写入路径：
   - ./output/<model_name>.bbmodel
   - ./output/<model_name>.glb

【美术与程序化贴图升级要求（v2.2）】
- 从零原创结构，严禁套用粗糙方砖人形模板。
- 在 allocTile 规范内，按部位切分 8~14 块专属材质瓦片，使用 Canvas createLinearGradient、逐像素色阶渐变、微噪点石纹、金属拉丝高光、星尘/符文/金边画出丰富色阶（避免整只怪共用 4~6 块死色平涂）。
- 统一“无五官”风格：避免写实人脸。

【双视角截图自检】
risky_eval 返回 uuid: Project.uuid、cubes、groups、glbBytes、anims。导出后用 set_camera_angle 拍摄 45° 正侧面图 + 45° 背面图，确认正面朝 +Z、关节无断节/无悬空、贴图层次丰富再汇报。

【本次评测题目】
- 模型名：monster_magic_astral_construct
- 派系：魔法（星界天文台）
- 体型分级：浮空远程狙击小怪（高约 24~30 格，可略微浮空 minY ≈ 1.5~3）
- 造型规格：
  * 主色调：白金圣石 #E2E8F0/#CBD5E1 + 鎏金星框 #F59E0B/#FDE047 + 苍蓝星光 #38BDF8/#E0F2FE
  * 头部：悬浮三向斜交发光星体核心，外围环绕双层倾斜闭合星环（用多段薄金片拼成闭合多边形/正交菱框，勿用零散碎棍）
  * 胸躯：浮雕圣石胸甲，胸口镶嵌发光浑天球/星核
  * 双臂：肩环 + 悬浮分段式法术手臂（无五官，无厚重方盒感）
  * 下身：多层斜张浮空法袍/花瓣石裙（360° 环绕，背面同样完整精致）
  * 动画要点：idle 悬浮呼吸 + 星环缓转；attack 星核聚能前射；hit 后仰微震；die 崩散下坠
```
