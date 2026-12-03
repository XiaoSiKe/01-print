# 离线字体来源

以下文件为上游 TTF 的无损 XZ 压缩，应用只将实际使用的字形写入导出的 PDF。

| 上游文件 | 固定来源 | 解压后 SHA-256 |
| --- | --- | --- |
| NotoSerifSC.ttf | [Noto CJK google-fonts](https://github.com/notofonts/noto-cjk/tree/9b0f1436e455d902de067a2501422e5dc71ad16b/google-fonts) | `71a8734b5b43ec5868ec4e352ea6394cd603c3877a6d321071579f1c658a752c` |
| NotoSansSC.ttf | [Noto CJK google-fonts](https://github.com/notofonts/noto-cjk/tree/9b0f1436e455d902de067a2501422e5dc71ad16b/google-fonts) | `b1736bb633392cfc59b50d97c353d234111bd1721c9c83eaf643eaab9392e7f9` |
| PlangothicP1-Regular.ttf | [遍黑体 V2.9.5795](https://github.com/Losketch/Plangothic-Project/releases/tag/V2.9.5795) | `322a96735fd2ee13bb58337e338d891eda3c3a8231f866222e684c9a4b1b5833` |
| PlangothicP2-Regular.ttf | [遍黑体 V2.9.5795](https://github.com/Losketch/Plangothic-Project/releases/tag/V2.9.5795) | `33d6a17c587fcce54bab5d0aeeeacd0c632e0d2fd4754c89af401d859207d44c` |
| Jigmo2.ttf | [字雲明朝 2025-09-12](https://kamichikoichi.github.io/jigmo/) | `5da3582efe77e22073b86b3b86b556d7111148a76b957cfb53318a91da2efff0` |
| Jigmo3.ttf | [字雲明朝 2025-09-12](https://kamichikoichi.github.io/jigmo/) | `815b18c1c670103723fe743090559208fdea47dc587ecb057a5a4721ee8dfeff` |

上游许可：[Noto Serif OFL](NotoSerif-OFL.txt)、[Noto Sans OFL](NotoSans-OFL.txt)、[Plangothic OFL](Plangothic-OFL.txt)。版权信息随原字体文件保留。应用在导出时将 Noto Sans 与遍黑体的所需常规字形合并为 Huoye Han Sans 字体子集。

字雲明朝扩展字形采用 [CC0 1.0](Jigmo-CC0.txt)。应用用思源宋体常规字形与所需扩展字形生成 Huoye Han Serif 字体子集。上游 ZIP 的 SHA-256 为 `5744c7386d129475d87607ca66d043c8793c65448adeaedc921b6931890e5d0b`。
