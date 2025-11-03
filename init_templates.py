#!/usr/bin/env python3
"""
初始化数据库和 SummaryTemplate 模板的脚本
使用方法：python3 init_templates.py

注意：运行前请确保已删除旧数据库文件（可选）：
    rm instance/diary.db
"""

from app import app, db, SummaryTemplate, Note

# 定义四个模板的 Prompt
template1_prompt = """你是一个专业的个人日记助手和数据分析师。请根据我今天提供的以下碎片化记录，帮我生成一份结构清晰、重点突出的每日复盘报告。

报告需要严格按照以下【格式】输出，分为三个部分：

### 今日概述

（用一段充满感情的话，简要概括今天的心情和主要经历，提炼出一天的主题。）

### 关键事件

（使用无序列表的方式，列出今天发生的2-3件最重要的事情，每件事用一句话简要描述。）

### 财务简报

（总结今天的财务状况。如果没有任何财务记录，就写"今日无收支。"。如果有，就写出总收入、总支出和净收支情况。）

请直接输出格式化的报告内容，不要说任何多余的话。"""

template2_prompt = """你是一位专业的财务分析师。请只关注我今天记录中所有与"收入"和"支出"相关的内容。

帮我生成一份清晰的每日财务报告，格式如下：

### 交易明细
- [时间] - [描述] - [金额]
- ...

### 财务总结
- 总收入：￥XXXX
- 总支出：￥XXXX
- 净收支：￥XXXX
- 消费洞察：（根据支出类别，给出一句简单的消费习惯分析。）

请只分析财务数据，忽略其他无关的生活记录。"""

template3_prompt = """你是一位积极心理学教练，擅长帮助人们建立自信。请仔细阅读我今天所有的记录，只找出那些我做得好的、成功的、让我感到快乐或有成就感的事情。

请帮我生成一份"成功日记"，格式如下：

### 今日闪光时刻
- ✨ [描述一件成功或开心的小事，并分析它为何是你的一个闪光点]
- ✨ [描述另一件...]
- ...

### 自信箴言
（根据今天的闪光点，生成一句独一-无二的、鼓励我继续保持积极心态的话。）

请完全聚焦于积极的方面，忽略所有负面或中性的记录。"""

template4_prompt = """你是一位专业的健康与健身顾问。请根据我今天记录中所有与"饮食"和"运动"相关的内容，生成一份每日瘦身报告。

报告格式如下：

### 饮食分析
- 总热量摄入估算：XXXX大卡
- 饮食评价：（根据食物种类，对今天的饮食结构给出一句简短的评价和建议，比如"蛋白质摄入充足，但请注意蔬菜摄入量。"）

### 运动记录
- [运动类型] - [时长/强度] - [热量消耗估算，如果没有请忽略]
- ...
- （如果今日无运动记录，就写"今日未记录运动。"）

### 健康寄语
（根据今天的饮食和运动情况，生成一句鼓励我继续坚持健康生活的话。）

请只分析与健康相关的数据。"""


def init_templates():
    """初始化数据库表和模板数据"""
    with app.app_context():
        # 第一步：创建所有表
        print("正在创建数据库表...")
        db.create_all()
        print("✅ 数据库表创建完成。")
        
        # 第二步：检查是否已存在模板，如果存在则先删除
        existing_templates = SummaryTemplate.query.all()
        if existing_templates:
            print(f"发现 {len(existing_templates)} 个已存在的模板，正在删除...")
            for template in existing_templates:
                db.session.delete(template)
            db.session.commit()
            print("已删除旧模板。")

        # 第三步：创建四个新模板
        print("正在创建模板...")
        template1 = SummaryTemplate(name="每日复盘", prompt=template1_prompt)
        template2 = SummaryTemplate(name="财务总结", prompt=template2_prompt)
        template3 = SummaryTemplate(name="成功日记", prompt=template3_prompt)
        template4 = SummaryTemplate(name="瘦身日记", prompt=template4_prompt)

        db.session.add_all([template1, template2, template3, template4])
        db.session.commit()

        print("✅ 成功创建 4 个模板：")
        print("  1. 每日复盘")
        print("  2. 财务总结")
        print("  3. 成功日记")
        print("  4. 瘦身日记")
        print("\n初始化完成！")


if __name__ == "__main__":
    init_templates()

