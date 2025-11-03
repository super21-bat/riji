from flask import Flask, render_template, request, redirect, url_for, jsonify, make_response
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text, or_, func
from datetime import datetime, date, timedelta
import requests
import os
import dateparser
import threading
import re
import json

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///diary.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

 


class Note(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    content = db.Column(db.Text, nullable=False)
    tags = db.Column(db.String(300))
    amount = db.Column(db.Float, nullable=True)
    transaction_type = db.Column(db.String(10), nullable=True)
    calories = db.Column(db.Integer, nullable=True)  # 用来存储估算的热量，允许为空
    created_at = db.Column(db.DateTime, nullable=True)


class DailySummary(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    summary_date = db.Column(db.Date, nullable=False)
    summary_content = db.Column(db.Text, nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey('summary_template.id'), nullable=True)
    is_outdated = db.Column(db.Boolean, default=False, nullable=False)
    summary_type = db.Column(db.String(20), default='daily', nullable=False)  # 总结类型：'daily' 或 'advanced'


class AdvancedSummary(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    summary_content = db.Column(db.Text, nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey('summary_template.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)


class SummaryTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(100), nullable=False)
    prompt = db.Column(db.Text, nullable=False)


def generate_tags_in_background(note_id, content):
    """在后台线程中为 Note 生成标签"""
    with app.app_context():
        try:
            # 调用 AI 模型提取标签
            url = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer c5113305-3842-45fc-95b7-0c0da1a07d4d",
            }
            data = {
                "model": "deepseek-v3-1-terminus",
                "messages": [
                    {
                        "role": "system",
                        "content": "你是一个文本分析助手，专门从用户输入的文本中提取核心关键词。请从用户的日记内容中提取3个最重要的中文关键词，并使用英文逗号分隔，不要包含序号或任何其他多余的文字。",
                    },
                    {"role": "user", "content": content},
                ],
                "temperature": 0.3,
            }
            response = requests.post(url, headers=headers, json=data)
            ai_tags = (response.json()["choices"][0]["message"]["content"] or "").strip()
            print(f"后台生成标签成功 (Note ID: {note_id}): {ai_tags}")
            
            # 更新数据库中的标签
            note = Note.query.get(note_id)
            if note:
                note.tags = ai_tags
                db.session.commit()
                print(f"标签已更新到数据库 (Note ID: {note_id})")
        except Exception as e:
            print(f"后台生成标签时发生错误 (Note ID: {note_id}): {e}")


def estimate_calories_in_background(note_id, content):
    """在后台线程中为 Note 估算热量"""
    with app.app_context():
        try:
            # 调用 AI 模型估算热量
            url = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer c5113305-3842-45fc-95b7-0c0da1a07d4d",
            }
            data = {
                "model": "deepseek-v3-1-terminus",
                "messages": [
                    {
                        "role": "system",
                        "content": "你是一个营养师。请只分析以下文本中的食物描述，并估算这些食物的总热量（单位是千卡/kcal）。请只返回一个纯数字，不要包含任何单位或文字。如果文本中没有描述任何食物，请只返回数字'0'。",
                    },
                    {"role": "user", "content": content},
                ],
                "temperature": 0.3,
            }
            response = requests.post(url, headers=headers, json=data)
            ai_calories_str = (response.json()["choices"][0]["message"]["content"] or "").strip()
            print(f"后台估算热量成功 (Note ID: {note_id}): {ai_calories_str}")
            
            # 将字符串安全地转换为整数
            calories_value = 0
            try:
                # 尝试提取字符串中的数字
                numbers = re.findall(r'\d+', ai_calories_str)
                if numbers:
                    calories_value = int(numbers[0])
                else:
                    calories_value = 0
            except (ValueError, IndexError):
                calories_value = 0
            
            print(f"转换后的热量值 (Note ID: {note_id}): {calories_value}")
            
            # 更新数据库中的热量
            note = Note.query.get(note_id)
            if note:
                note.calories = calories_value
                db.session.commit()
                print(f"热量已更新到数据库 (Note ID: {note_id})")
            else:
                print(f"警告：未找到 Note 记录 (ID: {note_id})，无法更新热量")
        except Exception as e:
            print(f"后台估算热量时发生错误 (Note ID: {note_id}): {e}")
            db.session.rollback()


def mark_summaries_outdated_for_date(target_date):
    """
    标记指定日期的所有总结为过时
    
    当该日期的原始记录（Note）被创建、更新或删除时，调用此函数
    将所有该日期的总结标记为 is_outdated = True，表示总结内容可能已过期
    
    Args:
        target_date: 目标日期（必须是纯净的 date 对象）
    """
    try:
        # 标准化日期：确保 target_date 是纯净的 date 对象
        if not isinstance(target_date, date):
            if isinstance(target_date, str):
                target_date = datetime.strptime(target_date, '%Y-%m-%d').date()
            elif hasattr(target_date, 'date'):
                target_date = target_date.date()
            else:
                print(f"错误：target_date 类型不正确: {type(target_date)}")
                return
        
        # 查询指定日期的所有总结记录（包括所有模板）
        summaries = DailySummary.query.filter_by(summary_date=target_date).all()
        if summaries:
            # 将所有这些总结的 is_outdated 字段设为 True（标记为过时）
            updated_count = 0
            for summary in summaries:
                summary.is_outdated = True  # 明确标记为过时
                updated_count += 1
            # 加固：确保状态变更被提交到数据库
            db.session.commit()
            print(f"[OUTDATED] 已标记 {updated_count} 个总结为过时 (日期: {target_date})，状态已提交到数据库")
        else:
            print(f"[OUTDATED] 日期 {target_date} 没有找到总结记录，无需标记")
    except Exception as e:
        print(f"[ERROR] 标记总结为过时时发生错误: {e}")
        import traceback
        print(f"[ERROR] 错误堆栈: {traceback.format_exc()}")
        db.session.rollback()


@app.route("/", methods=["GET", "POST"])
def index():
    
    if request.method == "POST":
        content = (request.form.get("content") or "").strip()
        amount_str = (request.form.get("amount") or "").strip()
        transaction_type = (request.form.get("transaction_type") or "").strip() or None
        if content:
            # 智能时间分析：使用 dateparser 从内容中解析时间
            created_at_time = datetime.now()  # 默认使用当前时间
            try:
                parsed_time = dateparser.parse(content)
                if parsed_time:
                    created_at_time = parsed_time
                    print(f"dateparser 成功解析时间: {created_at_time}")
                else:
                    print("dateparser 未识别到时间，使用当前时间")
            except Exception as e:
                print(f"dateparser 解析时间时发生错误: {e}")
                created_at_time = datetime.now()
            
            # 解析金额
            amount_value = None
            if amount_str:
                try:
                    amount_value = float(amount_str)
                except Exception:
                    amount_value = None

            # 立刻创建并保存 Note（标签暂时留空，稍后异步生成）
            note = Note(
                content=content,
                tags="生成中...",
                amount=amount_value,
                transaction_type=transaction_type,
                created_at=created_at_time,
            )
            db.session.add(note)
            db.session.commit()
            
            # 标记当天所有总结为过时
            # 标准化日期：确保传入的是纯净的 date 对象
            if created_at_time:
                note_date = created_at_time.date()  # 从 datetime 对象提取 date 对象
                mark_summaries_outdated_for_date(note_date)
            
            # 获取新创建的 Note ID
            new_note_id = note.id
            print(f"新记录已保存 (ID: {new_note_id})，正在后台生成标签...")
            
            # 启动后台线程生成标签
            thread = threading.Thread(target=generate_tags_in_background, args=(new_note_id, content))
            thread.start()
            
            # 启动后台线程估算热量
            calories_thread = threading.Thread(target=estimate_calories_in_background, args=(new_note_id, content))
            calories_thread.start()
        return redirect(url_for("index"))
    
    # 处理搜索参数
    search = (request.args.get("search") or "").strip()
    
    # 查询所有 Note 记录并按天分组（最简洁可靠的逻辑）
    notes_query = Note.query
    if search:
        notes_query = notes_query.filter(
            or_(
                Note.content.contains(search),
                Note.tags.contains(search),
            )
        )
    notes = notes_query.order_by(Note.created_at.desc()).all()
    
    grouped_notes = {}
    for note in notes:
        if note.created_at:
            day_key = note.created_at.strftime('%Y-%m-%d')
            if day_key not in grouped_notes:
                grouped_notes[day_key] = []
            grouped_notes[day_key].append(note)

    # 数据分家查询：彻底分离每日总结和高级总结
    # 1. 查询 DailySummary 表（只包含 daily 类型的总结）
    daily_summaries_records = DailySummary.query.filter_by(summary_type='daily').order_by(DailySummary.summary_date.desc()).all()
    
    # 创建嵌套式的 summaries_map 字典（只包含 daily 类型）
    # 结构：{date_str: {template_id: summary_obj, ...}, ...}
    summaries_map = {}
    
    # 遍历所有 daily 类型的 summary 记录
    for summary in daily_summaries_records:
        if summary.summary_date:
            # 第一层key：summary_date 转为字符串
            day_key = summary.summary_date.strftime('%Y-%m-%d')
            
            # 初始化第一层字典（如果不存在）
            if day_key not in summaries_map:
                summaries_map[day_key] = {}
            
            # 第二层key：template_id
            # value：summary 对象本身
            # 注意：如果同一日期和模板ID有多条记录，会保留最后一条（按查询顺序）
            template_id = summary.template_id if summary.template_id is not None else 0
            summaries_map[day_key][template_id] = summary
    
    # 2. 独立查询 AdvancedSummary 表（所有高级总结）
    advanced_summaries = AdvancedSummary.query.order_by(AdvancedSummary.created_at.desc()).all()
    
    # 调试日志：确认总结数据分离结果
    print(f"[DEBUG] index() - 数据分家查询结果:")
    print(f"  - DailySummary 记录数: {len(daily_summaries_records)}, summaries_map 包含 {len(summaries_map)} 个日期")
    print(f"  - AdvancedSummary 记录数: {len(advanced_summaries)}")
    
    # 详细打印 summaries_map 结构（用于排查）
    if summaries_map:
        print(f"[DEBUG] summaries_map (DailySummary) 结构详情:")
        for day_key, template_dict in summaries_map.items():
            template_ids = list(template_dict.keys())
            print(f"  - 日期 {day_key}: {len(template_dict)} 个模板 (模板IDs: {template_ids})")
            for template_id, summary_obj in template_dict.items():
                summary_preview = summary_obj.summary_content[:50] + "..." if len(summary_obj.summary_content) > 50 else summary_obj.summary_content
                print(f"    - 模板ID {template_id}: ID={summary_obj.id}, 过期={summary_obj.is_outdated}, 预览={summary_preview}")
    
    if advanced_summaries:
        print(f"[DEBUG] advanced_summaries (AdvancedSummary) 详情:")
        for summary_obj in advanced_summaries:
            summary_preview = summary_obj.summary_content[:50] + "..." if len(summary_obj.summary_content) > 50 else summary_obj.summary_content
            start_date_str = summary_obj.start_date.strftime('%Y-%m-%d') if summary_obj.start_date else ''
            end_date_str = summary_obj.end_date.strftime('%Y-%m-%d') if summary_obj.end_date else ''
            print(f"  - ID={summary_obj.id}, 日期范围={start_date_str} 至 {end_date_str}, 模板ID={summary_obj.template_id}, 创建时间={summary_obj.created_at}, 预览={summary_preview}")
    
    # 查询所有模板
    templates = SummaryTemplate.query.all()
    
    # 计算快速日期范围
    today = date.today()
    today_str = today.isoformat()
    
    # 计算昨天
    yesterday = today - timedelta(days=1)
    yesterday_str = yesterday.isoformat()
    
    # 计算本周（周一到周日）
    # weekday() 返回 0（周一）到 6（周日）
    days_since_monday = today.weekday()  # 0表示周一，6表示周日
    week_start = today - timedelta(days=days_since_monday)
    week_end = week_start + timedelta(days=6)
    week_start_str = week_start.isoformat()
    week_end_str = week_end.isoformat()
    
    # 计算本月（1号到月底）
    month_start = date(today.year, today.month, 1)
    # 计算下个月的第一天，然后减一天得到本月的最后一天
    if today.month == 12:
        next_month_start = date(today.year + 1, 1, 1)
    else:
        next_month_start = date(today.year, today.month + 1, 1)
    month_end = next_month_start - timedelta(days=1)
    month_start_str = month_start.isoformat()
    month_end_str = month_end.isoformat()
    
    # 构建快速日期范围列表（flatpickr 格式：对象数组）
    quick_ranges_list = [
        {
            "text": "今天",
            "start": today_str,
            "end": today_str
        },
        {
            "text": "昨天",
            "start": yesterday_str,
            "end": yesterday_str
        },
        {
            "text": "本周",
            "start": week_start_str,
            "end": week_end_str
        },
        {
            "text": "本月",
            "start": month_start_str,
            "end": month_end_str
        }
    ]
    
    # 将列表转换为 JSON 字符串
    quick_ranges_json = json.dumps(quick_ranges_list, ensure_ascii=False)
    
    # 确保数据都被传递给模板：
    # - grouped_notes: 包含所有天的所有碎片记录
    # - summaries_map: 嵌套字典，第一层key是日期字符串，第二层key是template_id，value是summary对象（只包含 daily 类型）
    #   结构示例：{'2025-11-03': {1: summary_obj_1, 4: summary_obj_4}, '2025-11-04': {1: summary_obj_7}}
    # - advanced_summaries: 列表，包含所有 advanced 类型的总结对象
    return render_template("index.html", notes=notes, grouped_notes=grouped_notes, summaries_map=summaries_map, advanced_summaries=advanced_summaries, search=search, templates=templates, quick_ranges_json=quick_ranges_json)


@app.route("/generate-summary", methods=["POST"])
def generate_summary():
    """生成总结的API端点，支持自定义模板和日期范围"""
    try:
        # 尝试从表单获取数据（优先），否则从 JSON 获取
        if request.form:
            template_id = request.form.get("template_id")
            start_date_str = request.form.get("start_date_str")
            end_date_str = request.form.get("end_date_str")
            summary_type = request.form.get("summary_type", "daily")
            # 转换 template_id 为整数
            if template_id:
                try:
                    template_id = int(template_id)
                except (ValueError, TypeError):
                    template_id = None
        else:
            data = request.get_json() or {}
            template_id = data.get("template_id")
            start_date_str = data.get("start_date_str")
            end_date_str = data.get("end_date_str")
            summary_type = data.get("summary_type", "daily")

        # 验证必要参数
        if not template_id or not start_date_str or not end_date_str:
            return redirect(url_for('index'))
        
        # 验证 summary_type 的有效值
        if summary_type not in ['daily', 'advanced']:
            summary_type = 'daily'  # 如果值无效，使用默认值

        # 根据 template_id 查询模板
        template = SummaryTemplate.query.get(template_id)
        if not template:
            return redirect(url_for('index'))

        template_prompt = template.prompt

        # 解析日期范围
        try:
            start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
        except ValueError:
            return redirect(url_for('index'))

        # 查询指定日期范围内的所有 Note 记录
        notes = Note.query.filter(
            func.date(Note.created_at) >= start_date,
            func.date(Note.created_at) <= end_date
        ).order_by(Note.created_at.asc(), Note.id.asc()).all()

        if not notes:
            return redirect(url_for('index'))

        # 拼接所有记录，包含完整信息（内容、财务、热量）
        parts = []
        for note in notes:
            if not note.content:
                continue
            
            # 基础内容
            note_line = note.content
            
            # 添加财务信息
            if note.amount is not None and note.transaction_type:
                try:
                    note_line += f" - {note.transaction_type} ￥{float(note.amount):.2f}"
                except Exception:
                    note_line += f" - {note.transaction_type} ￥{note.amount}"
            
            # 添加热量信息
            if note.calories and note.calories > 0:
                note_line += f" - 热量 {note.calories} 大卡"
            
            parts.append(note_line)
        
        combined_context = "\n".join(parts)

        # 调用 AI 模型生成总结
        summary_text = ""
        try:
            url = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer c5113305-3842-45fc-95b7-0c0da1a07d4d",
            }
            ai_data = {
                "model": "deepseek-v3-1-terminus",
                "messages": [
                    {
                        "role": "system",
                        "content": template_prompt,
                    },
                    {"role": "user", "content": combined_context},
                ],
                "temperature": 0.5,
            }
            response = requests.post(url, headers=headers, json=ai_data)
            print(f"AI 响应: {response.json()}")
            summary_text = (response.json()["choices"][0]["message"]["content"] or "").strip()
        except Exception as e:
            print(f"调用AI生成总结时发生错误: {e}")
            return redirect(url_for('index'))

        # 确保日期是纯净的 date 对象
        if not isinstance(start_date, date):
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        if not isinstance(end_date, date):
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        # 打印生成的总结内容摘要（用于验证）
        summary_preview = summary_text[:100] + "..." if len(summary_text) > 100 else summary_text
        print(f"[DEBUG] 准备保存总结 - 类型: {summary_type}, 起止日期: {start_date_str} 至 {end_date_str}, 模板ID: {template_id}, 内容长度: {len(summary_text)}, 内容预览: {summary_preview}")
        
        # 根据 summary_type 智能分流存储（统一在一个 try-except 块中处理）
        try:
            if summary_type == 'daily':
                # 存储到 DailySummary 表
                # 检查是否已存在针对同一天、同一模板的总结记录
                existing_summary = DailySummary.query.filter_by(
                    summary_date=end_date,
                    template_id=template_id
                ).first()
                
                if existing_summary:
                    # 如果存在，更新现有记录的总结内容
                    existing_summary.summary_content = summary_text
                    existing_summary.is_outdated = False
                    existing_summary.summary_type = 'daily'
                    summary_id = existing_summary.id
                    print(f"[SUCCESS] 已更新每日总结记录 (ID: {summary_id}, 日期: {end_date}, 模板ID: {template_id})")
                else:
                    # 如果不存在，创建一条新的 DailySummary 记录
                    new_summary = DailySummary(
                        summary_date=end_date,
                        summary_content=summary_text,
                        template_id=template_id,
                        is_outdated=False,
                        summary_type='daily'
                    )
                    db.session.add(new_summary)
                    summary_id = new_summary.id
                    print(f"[SUCCESS] 已创建新每日总结记录 (ID: {summary_id}, 日期: {end_date}, 模板ID: {template_id})")
            else:
                # 存储到 AdvancedSummary 表
                # 高级总结总是创建新记录（不检查是否已存在，允许同一时间范围有多个总结）
                new_advanced_summary = AdvancedSummary(
                    start_date=start_date,
                    end_date=end_date,
                    summary_content=summary_text,
                    template_id=template_id,
                    created_at=datetime.now()
                )
                db.session.add(new_advanced_summary)
                summary_id = new_advanced_summary.id
                print(f"[SUCCESS] 已创建新高级总结记录 (ID: {summary_id}, 日期范围: {start_date_str} 至 {end_date_str}, 模板ID: {template_id})")
            
            # 统一提交数据库更改
            db.session.commit()
            print(f"[SUCCESS] 已保存总结内容（前100字符）: {summary_preview}")
            
            # 成功后返回重定向，强制刷新页面
            return redirect(url_for('index'))
            
        except Exception as e:
            print(f"[ERROR] 保存总结到数据库时发生错误: {e}")
            import traceback
            print(f"[ERROR] 错误堆栈: {traceback.format_exc()}")
            db.session.rollback()
            return redirect(url_for('index'))

    except Exception as e:
        print(f"生成总结时发生错误: {e}")
        db.session.rollback()
        return redirect(url_for('index'))


@app.route("/delete/<int:note_id>", methods=["POST"])
def delete_note(note_id):
    note = Note.query.get_or_404(note_id)
    # 在删除前获取日期，用于标记总结为过时
    # 标准化日期：确保传入的是纯净的 date 对象
    note_date = None
    if note.created_at:
        note_date = note.created_at.date()  # 从 datetime 对象提取 date 对象
    
    db.session.delete(note)
    db.session.commit()
    
    # 标记当天所有总结为过时
    if note_date:
        mark_summaries_outdated_for_date(note_date)
    
    # 总是返回重定向，刷新页面
    return redirect(url_for("index"))


@app.route("/update/<int:note_id>", methods=["GET", "POST"])
def update_note(note_id):
    note = Note.query.get_or_404(note_id)
    if request.method == "POST":
        content = (request.form.get("content") or "").strip()
        amount_str = (request.form.get("amount") or "").strip()
        transaction_type = (request.form.get("transaction_type") or "").strip() or None
        
        if content:
            note.content = content
            
            amount_value = None
            if amount_str:
                try:
                    amount_value = float(amount_str)
                except Exception:
                    amount_value = None
            note.amount = amount_value
            note.transaction_type = transaction_type
            
            db.session.commit()
            
            # 标记当天所有总结为过时
            # 标准化日期：确保传入的是纯净的 date 对象
            if note.created_at:
                note_date = note.created_at.date()  # 从 datetime 对象提取 date 对象
                mark_summaries_outdated_for_date(note_date)
        return redirect(url_for("index"))
    
    return render_template("update.html", note=note)


@app.route("/inline-update/<int:note_id>", methods=["POST"])
def inline_update_note(note_id):
    note = Note.query.get_or_404(note_id)
    
    # 尝试从表单获取数据（优先），否则从 JSON 获取
    if request.form:
        field = request.form.get('field')
        value = request.form.get('value')
    else:
        data = request.get_json() or {}
        field = data.get('field')
        value = data.get('value')
    
    if not field or value is None:
        return redirect(url_for('index'))
    
    try:
        if field == 'content':
            note.content = value if value else ''
        elif field == 'amount':
            if value:
                try:
                    note.amount = float(value)
                except (ValueError, TypeError):
                    return redirect(url_for('index'))
            else:
                note.amount = None
        elif field == 'transaction_type':
            note.transaction_type = value if value in ['收入', '支出', ''] else None
        else:
            return redirect(url_for('index'))
        
        db.session.commit()
        
        # 标记当天所有总结为过时
        # 标准化日期：确保传入的是纯净的 date 对象
        affected_date = None
        if note.created_at:
            note_date = note.created_at.date()  # 从 datetime 对象提取 date 对象
            mark_summaries_outdated_for_date(note_date)
            affected_date = note_date.strftime('%Y-%m-%d')  # 转换为字符串用于返回
        
        # 成功后返回重定向，强制刷新页面
        return redirect(url_for('index'))
    except Exception as e:
        db.session.rollback()
        return redirect(url_for('index'))


@app.route("/bulk-delete", methods=["POST"])
def bulk_delete_notes():
    # 尝试从表单获取数据（优先），否则从 JSON 获取
    if request.form:
        ids_str = request.form.getlist('ids')  # form提交时，相同的name会返回列表
        ids = [int(id_str) for id_str in ids_str if id_str]
    else:
        data = request.get_json() or {}
        ids = data.get('ids', [])
    
    if not ids or not isinstance(ids, list):
        return redirect(url_for('index'))
    
    try:
        deleted_count = 0
        affected_dates = set()  # 收集受影响的日期
        for note_id in ids:
            try:
                note = Note.query.get(note_id)
                if note:
                    # 收集日期
                    if note.created_at:
                        affected_dates.add(note.created_at.date())
                    db.session.delete(note)
                    deleted_count += 1
            except Exception:
                continue
        
        db.session.commit()
        
        # 标记所有受影响日期的总结为过时
        # 标准化日期：affected_dates 中的日期都是通过 .date() 方法获得的纯净 date 对象
        for date_obj in affected_dates:
            mark_summaries_outdated_for_date(date_obj)  # date_obj 已经是 date 对象
        
        # 成功后返回重定向，强制刷新页面
        return redirect(url_for('index'))
    except Exception as e:
        db.session.rollback()
        return redirect(url_for('index'))


@app.route("/delete-summary", methods=["POST"])
def delete_summary():
    """
    删除高级总结的API端点
    支持单独删除和批量删除
    支持form提交和JSON提交
    """
    # 尝试从form获取数据（form提交）
    if request.form:
        ids_str = request.form.getlist('ids')  # form提交时，相同的name会返回列表
        ids = [int(id_str) for id_str in ids_str if id_str]
    else:
        # 尝试从JSON获取数据（向后兼容）
        data = request.get_json() or {}
        ids = data.get('ids', [])
    
    if not ids:
        return redirect(url_for("index"))
    
    if not isinstance(ids, list):
        return redirect(url_for("index"))
    
    try:
        deleted_count = 0
        for summary_id in ids:
            try:
                # 先尝试从 DailySummary 查找
                summary = DailySummary.query.get(summary_id)
                if summary:
                    db.session.delete(summary)
                    deleted_count += 1
                    print(f"[DELETE] 已删除每日总结记录 (ID: {summary_id}, 日期: {summary.summary_date}, 模板ID: {summary.template_id})")
                    continue
                
                # 如果没找到，尝试从 AdvancedSummary 查找
                advanced_summary = AdvancedSummary.query.get(summary_id)
                if advanced_summary:
                    db.session.delete(advanced_summary)
                    deleted_count += 1
                    start_date_str = advanced_summary.start_date.strftime('%Y-%m-%d') if advanced_summary.start_date else ''
                    end_date_str = advanced_summary.end_date.strftime('%Y-%m-%d') if advanced_summary.end_date else ''
                    print(f"[DELETE] 已删除高级总结记录 (ID: {summary_id}, 日期范围: {start_date_str} 至 {end_date_str}, 模板ID: {advanced_summary.template_id})")
                    continue
                
                print(f"[DELETE] 警告：未找到总结记录 (ID: {summary_id})")
            except Exception as e:
                print(f"[DELETE] 删除总结记录时发生错误 (ID: {summary_id}): {e}")
                continue
        
        db.session.commit()
        print(f"[DELETE] 成功删除 {deleted_count} 条总结记录")
        
        # 总是返回重定向，刷新页面
        return redirect(url_for("index"))
    except Exception as e:
        print(f"[ERROR] 删除总结时发生严重错误: {e}")
        db.session.rollback()
        return redirect(url_for("index"))


@app.route("/update-time/<int:note_id>", methods=["POST"])
def update_time(note_id):
    note = Note.query.get_or_404(note_id)
    
    # 只从表单获取数据
    new_time_str = (request.form.get('new_time') or "").strip()
    
    if not new_time_str:
        return redirect(url_for('index'))
    
    try:
        # 记录旧日期（如果有）
        # 标准化日期：确保传入的是纯净的 date 对象
        old_date = None
        if note.created_at:
            old_date = note.created_at.date()  # 从 datetime 对象提取 date 对象
        
        # 尝试解析时间字符串
        new_time = dateparser.parse(new_time_str)
        if new_time:
            note.created_at = new_time
            db.session.commit()
            
            # 标记旧日期和新日期的总结为过时
            # 标准化日期：确保传入的是纯净的 date 对象
            new_date = new_time.date()  # 从 datetime 对象提取 date 对象
            if old_date and old_date != new_date:
                # 如果日期改变了，标记两个日期都为过时
                mark_summaries_outdated_for_date(old_date)  # old_date 已经是 date 对象（通过 .date() 获得）
                mark_summaries_outdated_for_date(new_date)  # new_date 已经是 date 对象（通过 .date() 获得）
            elif new_date:
                # 如果日期没变或之前没有日期，只标记新日期
                mark_summaries_outdated_for_date(new_date)  # new_date 已经是 date 对象（通过 .date() 获得）
            
            print(f"成功更新记录 {note_id} 的时间为: {new_time}")
            
            # 成功后返回重定向，强制刷新页面
            return redirect(url_for('index'))
        else:
            print(f"无法解析时间字符串: {new_time_str}")
            return redirect(url_for('index'))
    except Exception as e:
        print(f"更新时间时发生错误: {e}")
        db.session.rollback()
        return redirect(url_for('index'))

@app.route("/summarize_legacy/<date_str>")
def summarize(date_str: str):
    try:
        target_date = datetime.fromisoformat(date_str).date()
    except Exception:
        return redirect(url_for("index"))

    # 查询当天所有 Note
    day_notes = Note.query.filter(func.date(Note.created_at) == date_str).order_by(Note.id.asc()).all()
    if not day_notes:
        return redirect(url_for("index"))

    # 拼接内容
    combined = "\n\n".join([n.content for n in day_notes if n.content])

    # 调用火山方舟生成总结
    summary_text = ""
    try:
        url = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer c5113305-3842-45fc-95b7-0c0da1a07d4d",
        }
        data = {
            "model": "deepseek-v3-1-terminus",
            "messages": [
                {
                    "role": "system",
                    "content": "你是一个写作与编辑助手。请将以下这些碎片化的日记内容，以第一人称的口吻，整合并润色成一篇通顺、连贯的单日日记。",
                },
                {"role": "user", "content": combined},
            ],
            "temperature": 0.5,
        }
        response = requests.post(url, headers=headers, json=data)
        print(response.json())
        summary_text = (response.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        print(f"调用AI生成每日总结时发生错误: {e}")
        summary_text = combined[:500]

    # 保存每日总结
    try:
        existing = DailySummary.query.filter_by(summary_date=target_date).first()
        if existing:
            existing.summary_content = summary_text
        else:
            ds = DailySummary(summary_date=target_date, summary_content=summary_text)
            db.session.add(ds)
        db.session.commit()
    except Exception as e:
        print(f"保存每日总结时发生错误: {e}")

    return redirect(url_for("index"))

@app.route('/export-data', methods=['POST'])
def export_data():
    """
    处理数据导出请求，使用 RFC 5987 标准处理中文文件名。
    """
    try:
        data = request.get_json()
        export_type = data.get('export_type')
        start_date_str = data.get('start_date_str')
        end_date_str = data.get('end_date_str')

        if not all([export_type, start_date_str, end_date_str]):
            return jsonify({"error": "Missing parameters"}), 400

        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        filename_base = "export"
        export_content = ""

        if export_type == 'raw':
            filename_base = "原始记录"
            notes = Note.query.filter(
                func.date(Note.created_at).between(start_date, end_date)
            ).order_by(Note.created_at.asc()).all()
            lines = [f"--- {filename_base} ({start_date_str} to {end_date_str}) ---"]
            for note in notes:
                lines.append(f"\nTime: {note.created_at.strftime('%Y-%m-%d %H:%M')}")
                lines.append(f"Content: {note.content}")
            export_content = "\n".join(lines)
        else:
            template = SummaryTemplate.query.get(int(export_type))
            if template:
                filename_base = template.name
                # 这里假设您有DailySummary模型，如果没有请相应修改
                summaries = DailySummary.query.filter(
                    DailySummary.summary_date.between(start_date, end_date),
                    DailySummary.template_id == int(export_type)
                ).order_by(DailySummary.summary_date.asc()).all()
                lines = [f"--- {filename_base} ({start_date_str} to {end_date_str}) ---"]
                for summary in summaries:
                    lines.append(f"\nDate: {summary.summary_date.strftime('%Y-%m-%d')}")
                    lines.append(summary.summary_content)
                export_content = "\n".join(lines)

        final_filename = f"{filename_base}_{start_date_str}_至_{end_date_str}.txt"

        if not export_content:
            export_content = "No data to export in the selected range."

        response = make_response(export_content)
        
        # --- 唯一的、最终的、决定性的编码行 ---
        from urllib.parse import quote
        encoded_filename = quote(final_filename)
        response.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded_filename}"
        # -----------------------------------------
        
        response.headers["Content-Type"] = "text/plain; charset=utf-8"
        
        return response

    except Exception as e:
        print(f"Error during export: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/test-db-write')
def test_db_write():
    """
    这是一个最简单的数据库写入测试路由。
    """
    try:
        print("--- 开始测试数据库写入 ---")
        # 创建一条虚拟的总结记录
        test_summary = DailySummary(
            summary_date=date.today(),
            summary_content=f"这是一条在 {datetime.now()} 写入的测试总结。",
            template_id=1, # 假设模板1存在
            is_outdated=False
        )
        db.session.add(test_summary)
        db.session.commit()
        print("--- db.session.commit() 执行完毕 ---")
        return "数据库写入测试成功！请访问 /test-db-read 查看结果。"
    except Exception as e:
        print(f"--- 数据库写入时发生严重错误: {e} ---")
        db.session.rollback() # 出错时回滚
        return f"数据库写入失败，错误信息: {e}"

@app.route('/test-db-read')
def test_db_read():
    """
    这是一个读取 DailySummary 表所有内容的路由。
    """
    print("--- 开始读取 DailySummary 表 ---")
    summaries = DailySummary.query.all()
    if not summaries:
        return "DailySummary 表是空的。"
    
    output_lines = ["<h1>DailySummary 表中的所有内容：</h1>"]
    for s in summaries:
        output_lines.append(f"<p>ID: {s.id}, 日期: {s.summary_date}, 内容: '{s.summary_content}', 过期: {s.is_outdated}</p>")
    
    return "".join(output_lines)

if __name__ == "__main__":
    with app.app_context():
        db.create_all()  # 这会自动创建所有已定义的模型对应的表，包括 AdvancedSummary
        # 如果历史表缺少列，补充添加
        try:
            result = db.session.execute(text("PRAGMA table_info(note)"))
            columns = [row[1] for row in result]
            if "tags" not in columns:
                db.session.execute(text("ALTER TABLE note ADD COLUMN tags VARCHAR(300)"))
                db.session.commit()
            if "amount" not in columns:
                db.session.execute(text("ALTER TABLE note ADD COLUMN amount REAL"))
                db.session.commit()
            if "transaction_type" not in columns:
                db.session.execute(text("ALTER TABLE note ADD COLUMN transaction_type VARCHAR(10)"))
                db.session.commit()
            if "created_at" not in columns:
                db.session.execute(text("ALTER TABLE note ADD COLUMN created_at TIMESTAMP"))
                db.session.commit()
                # 回填旧数据的创建时间
                db.session.execute(text("UPDATE note SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
                db.session.commit()
            # 检查 daily_summary 表是否有 template_id 字段
            try:
                result = db.session.execute(text("PRAGMA table_info(daily_summary)"))
                columns = [row[1] for row in result]
                if "template_id" not in columns:
                    db.session.execute(text("ALTER TABLE daily_summary ADD COLUMN template_id INTEGER"))
                    db.session.commit()
                    print("已添加 daily_summary.template_id 字段")
                if "is_outdated" not in columns:
                    db.session.execute(text("ALTER TABLE daily_summary ADD COLUMN is_outdated BOOLEAN DEFAULT 0"))
                    db.session.commit()
                    print("已添加 daily_summary.is_outdated 字段")
                if "summary_type" not in columns:
                    db.session.execute(text("ALTER TABLE daily_summary ADD COLUMN summary_type VARCHAR(20) DEFAULT 'daily'"))
                    db.session.commit()
                    print("已添加 daily_summary.summary_type 字段")
                    # 将现有记录的 summary_type 设置为 'daily'
                    db.session.execute(text("UPDATE daily_summary SET summary_type = 'daily' WHERE summary_type IS NULL"))
                    db.session.commit()
                    print("已将所有现有记录的 summary_type 设置为 'daily'")
            except Exception as e:
                print(f"检查 daily_summary 表结构时发生错误: {e}")
        except Exception:
            pass
    app.run(host="127.0.0.1", port=5000, debug=True)


