from flask import Blueprint, render_template, request, flash, redirect, url_for, current_app
from flask_login import login_required, current_user
import pandas as pd
import math
import os
from app import db
from app.models import Teacher, Availability, Subject, SchoolClass, ScheduledClass, ClassOffering, User
from app.decorators import admin_required
from collections import defaultdict
from sqlalchemy import delete, func
from sqlalchemy.orm import joinedload

bp = Blueprint('main', __name__)

# --- LÓGICA DO ALGORITMO DE GERAÇÃO (AGORA DENTRO DE ROUTES.PY) ---

def get_slot_sort_key(slot_tuple):
    day, shift, period = slot_tuple
    day_map = {'2ª': 0, '3ª': 1, '4ª': 2, '5ª': 3, '6ª': 4, 'Sab': 5}
    shift_map = {'Manhã': 0, 'Tarde': 1, 'Noite': 2}
    period_val = int(str(period).replace('ª', ''))
    return (day_map.get(day, 99), shift_map.get(shift, 99), period_val)

def get_valid_class_slots(school_class):
    shift_name = school_class.shift
    valid_shifts = ['Manhã', 'Tarde'] if shift_name == 'Integral' else [shift_name]
    all_periods = [f"{i}ª" for i in range(1, 7)]
    if 'Noite' in valid_shifts:
        all_periods = [f"{i}ª" for i in range(1, 5)]
    return {(s, p) for s in valid_shifts for p in all_periods}

def calculate_teacher_availability_score(teacher, school_class):
    """Calcula um score de disponibilidade do professor para a turma."""
    valid_slots = get_valid_class_slots(school_class)
    teacher_availabilities = teacher.availabilities.all()
    
    # Conta quantos slots válidos o professor tem
    valid_teacher_slots = len([a for a in teacher_availabilities 
                              if (a.shift, a.period) in valid_slots])
    
    return valid_teacher_slots

def generate_schedule_by_shift(shift_type):
    """
    Gera horário otimizado separado por turno (versão simplificada sem divisão).
    """
    # Limpa apenas as aulas do turno específico
    if shift_type == 'diurno':
        db.session.execute(delete(ScheduledClass).where(
            ScheduledClass.school_class_id.in_(
                db.session.query(SchoolClass.id).filter(SchoolClass.shift.in_(['Manhã', 'Tarde', 'Integral']))
            )
        ))
    else:  # noturno
        db.session.execute(delete(ScheduledClass).where(
            ScheduledClass.school_class_id.in_(
                db.session.query(SchoolClass.id).filter(SchoolClass.shift == 'Noite')
            )
        ))
    db.session.commit()

    # Filtra ofertas por turno
    if shift_type == 'diurno':
        all_offerings = ClassOffering.query.join(SchoolClass).filter(
            SchoolClass.shift.in_(['Manhã', 'Tarde', 'Integral'])
        ).options(
            joinedload(ClassOffering.teacher),
            joinedload(ClassOffering.school_class),
            joinedload(ClassOffering.subject)
        ).all()
    else:  # noturno
        all_offerings = ClassOffering.query.join(SchoolClass).filter(
            SchoolClass.shift == 'Noite'
        ).options(
            joinedload(ClassOffering.teacher),
            joinedload(ClassOffering.school_class),
            joinedload(ClassOffering.subject)
        ).all()

    if not all_offerings:
        return []

    class_slots_occupied = set()
    teacher_slots_occupied = set()
    unassigned_lessons = []
    
    def calculate_difficulty(off):
        """Calcula a dificuldade de alocação de uma oferta."""
        num_periods = off.num_periods
        sc = off.school_class
        teacher = off.teacher
        
        availability_score = calculate_teacher_availability_score(teacher, sc)
        
        if availability_score == 0:
            return 999
        
        difficulty = num_periods / availability_score
        
        if num_periods <= 2:
            difficulty *= 0.8
        
        return difficulty

    # Ordena por dificuldade (mais difícil primeiro)
    sorted_offerings = sorted(all_offerings, key=calculate_difficulty, reverse=True)
    newly_scheduled_buffer = []

    for off in sorted_offerings:
        sc, t, num_periods = off.school_class, off.teacher, off.num_periods
        
        valid_class_slots = get_valid_class_slots(sc)
        teacher_availabilities = t.availabilities.all()
        teacher_avail_slots = {(a.shift, a.period) for a in teacher_availabilities}
        
        # Verifica se há slots em comum
        common_slots = valid_class_slots.intersection(teacher_avail_slots)
        if not common_slots:
            unassigned_lessons.append(f"<b>[CONFLITO DE TURNO]</b>: {off.subject.name} para {t.name} na turma {sc.name} ({0}/{num_periods})")
            continue

        # Encontra todos os slots possíveis ordenados por preferência
        possible_slots = []
        for a in teacher_availabilities:
            if (a.shift, a.period) in valid_class_slots:
                possible_slots.append((a.day_of_week, a.shift, a.period))
        
        possible_slots.sort(key=get_slot_sort_key)
        
        if not possible_slots:
            unassigned_lessons.append(f"<b>[SEM HORÁRIOS EM COMUM]</b>: {off.subject.name} para {t.name} na turma {sc.name} ({0}/{num_periods})")
            continue
            
        assigned = 0
        for day, shift, period in possible_slots:
            if assigned >= num_periods: 
                break
                
            class_key = (sc.id, day, shift, period)
            teacher_key = (t.id, day, shift, period)

            if class_key not in class_slots_occupied and teacher_key not in teacher_slots_occupied:
                scheduled_class = ScheduledClass(
                    school_class_id=sc.id, 
                    subject_id=off.subject_id, 
                    teacher_id=t.id, 
                    day_of_week=day, 
                    shift=shift, 
                    period=period
                )
                newly_scheduled_buffer.append(scheduled_class)
                class_slots_occupied.add(class_key)
                teacher_slots_occupied.add(teacher_key)
                assigned += 1
        
        if assigned < num_periods:
            unassigned_lessons.append(f"<b>[SATURAÇÃO DE HORÁRIO]</b>: {off.subject.name} para {t.name} na turma {sc.name} ({assigned}/{num_periods})")

    if newly_scheduled_buffer:
        db.session.bulk_save_objects(newly_scheduled_buffer)
    
    db.session.commit()
    return unassigned_lessons

def generate_schedule():
    """
    Algoritmo que gera horários separados por turno (diurno e noturno).
    """
    all_unassigned = []
    
    # Gera horário diurno
    diurno_unassigned = generate_schedule_by_shift('diurno')
    if diurno_unassigned:
        all_unassigned.append("<h5>📅 Horário Diurno (Manhã/Tarde/Integral):</h5>")
        all_unassigned.extend(diurno_unassigned)
    
    # Gera horário noturno
    noturno_unassigned = generate_schedule_by_shift('noturno')
    if noturno_unassigned:
        all_unassigned.append("<h5>🌙 Horário Noturno:</h5>")
        all_unassigned.extend(noturno_unassigned)
    
    return all_unassigned

# --- ROTAS PRINCIPAIS ---

@bp.route('/')
@bp.route('/index')
@login_required
def index():
    selected_class_id = request.args.get('turma_id', type=int)
    selected_teacher_id = request.args.get('professor_id', type=int)
    query = ScheduledClass.query.options(
        joinedload(ScheduledClass.school_class), 
        joinedload(ScheduledClass.subject), 
        joinedload(ScheduledClass.teacher)
    )
    if selected_class_id: query = query.filter(ScheduledClass.school_class_id == selected_class_id)
    if selected_teacher_id: query = query.filter(ScheduledClass.teacher_id == selected_teacher_id)
    scheduled_classes = query.all()
    
    # Organiza os horários em grids separados
    day_grid, night_grid = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(list))
    
    for sc in scheduled_classes:
        time_slot = f"{sc.shift} - {sc.period}"
        class_data = {
            'subject': sc.subject.name, 
            'teacher': sc.teacher.name, 
            'class': sc.school_class.name,
            'class_id': sc.school_class_id,
            'teacher_id': sc.teacher_id,
            'is_division': False  # Versão simplificada
        }
        
        # Separa por turno
        if sc.school_class.shift == 'Noite':
            night_grid[time_slot][sc.day_of_week].append(class_data)
        else:
            day_grid[time_slot][sc.day_of_week].append(class_data)
            
    all_classes = SchoolClass.query.order_by(SchoolClass.name).all()
    all_teachers = Teacher.query.order_by(Teacher.name).all()
    dias_semana = ['2ª', '3ª', '4ª', '5ª', '6ª']
    day_horarios = [f"{turno} - {p}ª" for turno in ['Manhã', 'Tarde'] for p in range(1, 7)]
    night_horarios = [f"Noite - {p}ª" for p in range(1, 5)]
    
    return render_template('dashboard.html', 
                         title='Dashboard', 
                         day_grid=day_grid, 
                         night_grid=night_grid, 
                         day_horarios=day_horarios, 
                         night_horarios=night_horarios, 
                         all_classes=all_classes, 
                         all_teachers=all_teachers, 
                         dias_semana=dias_semana, 
                         selected_class_id=selected_class_id, 
                         selected_teacher_id=selected_teacher_id)

@bp.route('/gerar-horario', methods=['POST'])
@login_required
@admin_required
def gerar_horario_route():
    try:
        # Adiciona um pequeno delay para mostrar o carregamento
        import time
        time.sleep(0.5)  # Simula processamento
        
        aulas_nao_alocadas = generate_schedule()
        if not aulas_nao_alocadas:
            flash('✅ Horário gerado com sucesso! (Diurno e Noturno)', 'success')
        else:
            warnings = "⚠️ Horário gerado, mas algumas aulas não foram alocadas: <br><br>" + "<br>".join(aulas_nao_alocadas[:30])
            if len(aulas_nao_alocadas) > 30: 
                warnings += "<br>... e mais."
            flash(warnings, 'warning')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erro ao gerar horário: {e}", exc_info=True)
        flash(f'❌ Erro crítico ao gerar horário: {str(e)}', 'danger')
    return redirect(url_for('main.index'))

@bp.route('/exportar-excel')
@login_required
@admin_required
def exportar_excel():
    """Exporta o horário atual para Excel no formato da imagem."""
    try:
        import pandas as pd
        from io import BytesIO
        from flask import send_file
        from datetime import datetime
        
        # Busca todas as aulas agendadas
        scheduled_classes = ScheduledClass.query.options(
            joinedload(ScheduledClass.school_class),
            joinedload(ScheduledClass.subject),
            joinedload(ScheduledClass.teacher)
        ).all()
        
        if not scheduled_classes:
            flash('❌ Nenhum horário encontrado para exportar.', 'danger')
            return redirect(url_for('main.index'))
        
        # Organiza os dados por turma
        turmas_data = {}
        dias_semana = ['SEGUNDA', 'TERÇA', 'QUARTA', 'QUINTA', 'SEXTA']
        
        for sc in scheduled_classes:
            turma_name = sc.school_class.name
            if turma_name not in turmas_data:
                turmas_data[turma_name] = {}
            
            # Converte dia da semana para formato da imagem
            dia_map = {'2ª': 'SEGUNDA', '3ª': 'TERÇA', '4ª': 'QUARTA', '5ª': 'QUINTA', '6ª': 'SEXTA'}
            dia = dia_map.get(sc.day_of_week, sc.day_of_week)
            
            # Formata horário
            horario = f"{sc.shift} - {sc.period}"
            
            # Formata professores (versão simplificada)
            professores_str = sc.teacher.name
            
            # Adiciona à estrutura de dados
            if horario not in turmas_data[turma_name]:
                turmas_data[turma_name][horario] = {}
            
            turmas_data[turma_name][horario][dia] = {
                'disciplina': sc.subject.name.upper(),
                'professores': professores_str
            }
        
        # Cria o arquivo Excel
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            for turma_name, horarios_data in turmas_data.items():
                # Cria DataFrame para esta turma
                rows = []
                
                # Ordena horários
                horarios_ordenados = sorted(horarios_data.keys(), key=lambda x: (
                    'Manhã' in x, 'Tarde' in x, 'Noite' in x,
                    int(x.split(' - ')[1].replace('ª', ''))
                ))
                
                for horario in horarios_ordenados:
                    row = {'Horário': horario}
                    for dia in dias_semana:
                        if dia in horarios_data[horario]:
                            aula = horarios_data[horario][dia]
                            row[dia] = f"{aula['disciplina']}\n{aula['professores']}"
                        else:
                            row[dia] = ""
                    rows.append(row)
                
                df = pd.DataFrame(rows)
                
                # Salva no Excel
                sheet_name = turma_name[:31]  # Limita nome da planilha
                df.to_excel(writer, sheet_name=sheet_name, index=False)
                
                # Ajusta largura das colunas
                worksheet = writer.sheets[sheet_name]
                for column in worksheet.columns:
                    max_length = 0
                    column_letter = column[0].column_letter
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 50)
                    worksheet.column_dimensions[column_letter].width = adjusted_width
        
        output.seek(0)
        
        # Nome do arquivo
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'horario_gerado_{timestamp}.xlsx'
        
        return send_file(
            output,
            as_attachment=True,
            download_name=filename,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        
    except Exception as e:
        current_app.logger.error(f"Erro ao exportar Excel: {e}", exc_info=True)
        flash(f'❌ Erro ao exportar horário: {str(e)}', 'danger')
        return redirect(url_for('main.index'))
