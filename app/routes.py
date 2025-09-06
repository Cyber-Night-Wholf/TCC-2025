from flask import Blueprint, jsonify, render_template, request, flash, redirect, url_for, current_app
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
    Gera horário otimizado com algoritmo inteligente para minimizar conflitos.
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
            difficulty *= 0.7
        
        if availability_score >= 10:
            difficulty *= 0.8
        
        return difficulty

    # Ordena por dificuldade (mais difícil primeiro)
    sorted_offerings = sorted(all_offerings, key=calculate_difficulty, reverse=True)
    newly_scheduled_buffer = []

    # Primeira passada: tenta alocar todas as aulas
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

    # Segunda passada: tenta alocar aulas não alocadas em slots alternativos
    if unassigned_lessons:
        # Filtra apenas as aulas que não foram alocadas
        unallocated_offerings = []
        for off in sorted_offerings:
            sc, t = off.school_class, off.teacher
            allocated_count = len([s for s in newly_scheduled_buffer 
                                 if s.school_class_id == sc.id and s.subject_id == off.subject_id and s.teacher_id == t.id])
            if allocated_count < off.num_periods: # Use off.num_periods here
                unallocated_offerings.append((off, off.num_periods - allocated_count)) # Use off.num_periods here
        
        # Tenta alocar as aulas restantes em slots alternativos
        for off, remaining_periods in unallocated_offerings:
            sc, t = off.school_class, off.teacher
            
            valid_class_slots = get_valid_class_slots(sc)
            teacher_availabilities = t.availabilities.all()
            
            # Encontra slots alternativos (mesmo que já ocupados por outras turmas)
            alternative_slots = []
            for a in teacher_availabilities:
                if (a.shift, a.period) in valid_class_slots:
                    alternative_slots.append((a.day_of_week, a.shift, a.period))
            
            alternative_slots.sort(key=get_slot_sort_key)
            
            assigned = 0
            for day, shift, period in alternative_slots:
                if assigned >= remaining_periods:
                    break
                    
                teacher_key = (t.id, day, shift, period)
                
                # Verifica apenas se o professor está disponível
                if teacher_key not in teacher_slots_occupied:
                    scheduled_class = ScheduledClass(
                        school_class_id=sc.id, 
                        subject_id=off.subject_id, 
                        teacher_id=t.id, 
                        day_of_week=day, 
                        shift=shift, 
                        period=period
                    )
                    newly_scheduled_buffer.append(scheduled_class)
                    teacher_slots_occupied.add(teacher_key)
                    assigned += 1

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
        # ATUALIZAÇÃO: Usando o método to_dict() para obter os dados, incluindo o ID.
        class_data = sc.to_dict() 
        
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

# NOVA ROTA PARA SALVAR AS MUDANÇAS DO DRAG-AND-DROP
@bp.route('/update_schedule', methods=['POST'])
@login_required
@admin_required
def update_schedule():
    data = request.json
    try:
        schedule_id = data['schedule_id']
        new_day = data['day']
        new_shift = data['shift']
        new_period = data['period']

        # Encontra a aula que foi movida
        class_to_update = db.session.get(ScheduledClass, schedule_id)
        if not class_to_update:
            return jsonify({'status': 'error', 'message': 'Aula não encontrada.'}), 404

        # --- Validação de Conflito ---
        # 1. Verifica se o professor já tem uma aula nesse novo horário
        teacher_conflict = ScheduledClass.query.filter(
            ScheduledClass.teacher_id == class_to_update.teacher_id,
            ScheduledClass.day_of_week == new_day,
            ScheduledClass.shift == new_shift,
            ScheduledClass.period == new_period,
            ScheduledClass.id != schedule_id  # Exclui a própria aula que está sendo movida
        ).first()

        if teacher_conflict:
            return jsonify({
                'status': 'error', 
                'message': f'Conflito! O professor {class_to_update.teacher.name} já tem uma aula neste horário.'
            }), 409 # 409 Conflict

        # Atualiza os dados da aula
        class_to_update.day_of_week = new_day
        class_to_update.shift = new_shift
        class_to_update.period = new_period
        
        db.session.commit()
        
        return jsonify({'status': 'success', 'message': 'Horário atualizado com sucesso!'})

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Erro ao atualizar horário: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500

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


def clear_database_for_new_import():
    db.session.execute(delete(ScheduledClass))
    db.session.execute(delete(ClassOffering))
    db.session.execute(delete(Availability))
    db.session.execute(delete(Subject))
    db.session.execute(delete(SchoolClass))
    db.session.execute(delete(Teacher))

@bp.route('/importar', methods=['GET', 'POST'])
@login_required
@admin_required
def importar_dados():
    if request.method == 'POST':
        file_disp = request.files.get('file_disponibilidade')
        file_quadro = request.files.get('file_quadro')

        if not file_disp or not file_quadro or not file_disp.filename or not file_quadro.filename:
            flash('Ambos os arquivos são necessários.', 'danger')
            return redirect(request.url)

        try:
            # --- FASE 1: LEITURA E VALIDAÇÃO ---
            
            file_extension = os.path.splitext(file_quadro.filename)[1].lower()
            if file_extension == '.csv':
                df_quadro = pd.read_csv(file_quadro, skiprows=2, sep=None, encoding='utf-8-sig', engine='python').fillna('')
            elif file_extension in ['.xlsx', '.xls']:
                df_quadro = pd.read_excel(file_quadro, header=2).fillna('')
            else:
                raise ValueError(f"Formato de arquivo não suportado: '{file_extension}'. Por favor, envie um arquivo .xlsx ou .csv.")

            original_columns = {str(c).strip().lower() for c in df_quadro.columns}
            
            col_map = {
                'professor ministrando': 'professor',
                'cód turma': 'code',
                'nome da turma': 'class_name',
                'componente': 'subject',
                'período': 'shift_raw',
                'ha': 'workload'
            }

            required_original_cols = set(col_map.keys())
            missing_cols = required_original_cols - original_columns
            if missing_cols:
                raise ValueError(f"Colunas obrigatórias não encontradas no 'Quadro de Aulas'. Verifique os títulos no seu arquivo: {', '.join(missing_cols)}")
            
            df_quadro.columns = [str(c).strip().lower() for c in df_quadro.columns]
            df_quadro.rename(columns=col_map, inplace=True)
            
            df_disp = pd.read_excel(file_disp, header=None).fillna('')
            
            # --- FASE 2: PARSING DOS DADOS EM MEMÓRIA ---
            avail_tuples, teachers_in_disp, current_teacher = [], set(), None
            for _, row in df_disp.iterrows():
                cell_a = str(row.iloc[0]).strip()
                if 'Docente:' in cell_a:
                    current_teacher = cell_a.split('Docente:')[1].strip()
                    if current_teacher: teachers_in_disp.add(current_teacher)
                elif current_teacher and ('ª' in cell_a or 'º' in cell_a):
                    if not any(str(row.iloc[i]).strip().upper() == 'X' for i in range(1, len(row))): continue
                    
                    period_m, period_t, period_n = str(row.iloc[0]).strip(), str(row.iloc[8]).strip(), str(row.iloc[16]).strip()
                    for day_idx, day_name in enumerate(['2ª', '3ª', '4ª', '5ª', '6ª', 'Sab']):
                        if period_m and str(row.iloc[1 + day_idx]).strip().upper() == 'X':
                            avail_tuples.append((current_teacher, day_name, 'Manhã', period_m))
                        if period_t and str(row.iloc[9 + day_idx]).strip().upper() == 'X':
                            avail_tuples.append((current_teacher, day_name, 'Tarde', period_t))
                        if period_n and str(row.iloc[17 + day_idx]).strip().upper() == 'X':
                             avail_tuples.append((current_teacher, day_name, 'Noite', period_n))

            aggregated_offerings, classes_map, subjects_set, teachers_in_quadro = defaultdict(int), {}, set(), set()
            
            internal_cols = list(col_map.values())
            for index, row in df_quadro.iterrows():
                t_name, c_code, c_name, s_name, shift_raw, ha_str = (str(row.get(c, '')).strip() for c in internal_cols)
                if not all([t_name, c_code, c_name, s_name, shift_raw, ha_str]): continue
                
                try:
                    num_periods = math.ceil(float(str(ha_str).replace(',', '.')))
                except (ValueError, TypeError):
                    raise ValueError(f"Erro na linha {index + 4} do Quadro de Aulas: Carga horária 'HA' ('{ha_str}') não é um número válido.")

                key = (t_name, c_code, s_name)
                aggregated_offerings[key] += num_periods
                
                shift_l = shift_raw.lower()
                c_shift = 'Manhã' if 'manhã' in shift_l else 'Tarde' if 'tarde' in shift_l else 'Noite' if 'noite' in shift_l else 'Integral'
                if c_code not in classes_map: classes_map[c_code] = (c_name, c_shift)
                subjects_set.add(s_name)
                teachers_in_quadro.add(t_name)

            # --- FASE 3: TRANSAÇÃO ATÔMICA NO BANCO DE DADOS ---
            with db.session.begin_nested():
                clear_database_for_new_import()
                
                db.session.bulk_insert_mappings(Teacher, [{'name': n} for n in teachers_in_disp.union(teachers_in_quadro) if n])
                db.session.bulk_insert_mappings(SchoolClass, [{'name': v[0], 'code': k, 'shift': v[1]} for k, v in classes_map.items()])
                db.session.bulk_insert_mappings(Subject, [{'name': n} for n in subjects_set if n])
            db.session.commit()

            teacher_map = {t.name: t.id for t in Teacher.query.all()}
            class_map = {c.code: c.id for c in SchoolClass.query.all()}
            subject_map = {s.name: s.id for s in Subject.query.all()}
            
            with db.session.begin_nested():
                avail_mappings = [{'teacher_id': teacher_map.get(name), 'day_of_week': d, 'shift': s, 'period': p} for name, d, s, p in avail_tuples if teacher_map.get(name)]
                if avail_mappings: db.session.bulk_insert_mappings(Availability, avail_mappings)

                offerings_to_insert = []
                for (t_name, c_code, s_name), n_periods in aggregated_offerings.items():
                    t_id, c_id, s_id = teacher_map.get(t_name), class_map.get(c_code), subject_map.get(s_name)
                    if all([t_id, c_id, s_id]):
                        offerings_to_insert.append({'school_class_id': c_id, 'subject_id': s_id, 'teacher_id': t_id, 'num_periods': n_periods})
                
                if offerings_to_insert: db.session.bulk_insert_mappings(ClassOffering, offerings_to_insert)
            db.session.commit()

            flash('Dados importados e salvos com sucesso!', 'success')

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erro na importação: {e}", exc_info=True)
            flash(f'Ocorreu um erro grave durante a importação: {str(e)}. Nenhuma alteração foi salva no banco de dados.', 'danger')
        
        return redirect(url_for('main.index'))
    return render_template('importar.html', title='Importar Dados')


# --- ROTAS DE GERENCIAMENTO DE TURMAS ---

@bp.route('/turmas', methods=['GET', 'POST'])
@login_required
@admin_required
def ver_turmas():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        code = request.form.get('code', '').strip()
        shift = request.form.get('shift', '').strip()
        
        if name and code and shift and not SchoolClass.query.filter_by(code=code).first():
            new_class = SchoolClass(name=name, code=code, shift=shift)
            db.session.add(new_class)
            db.session.commit()
            flash('Turma adicionada com sucesso!', 'success')
        else:
            flash('Dados inválidos ou código da turma já existente.', 'danger')
        return redirect(url_for('main.ver_turmas'))
        
    turmas = SchoolClass.query.order_by(SchoolClass.name).all()
    return render_template('turmas.html', title='Gerenciar Turmas', turmas=turmas)

@bp.route('/turmas/editar/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def editar_turma(id):
    turma = db.get_or_404(SchoolClass, id)
    if request.method == 'POST':
        turma.name = request.form.get('name', '').strip()
        turma.code = request.form.get('code', '').strip()
        turma.shift = request.form.get('shift', '').strip()
        db.session.commit()
        flash('Turma atualizada com sucesso!', 'success')
        return redirect(url_for('main.ver_turmas'))
    return render_template('editar_turma.html', title='Editar Turma', turma=turma)

@bp.route('/turmas/deletar/<int:id>', methods=['POST'])
@login_required
@admin_required
def deletar_turma(id):
    turma = db.get_or_404(SchoolClass, id)
    db.session.delete(turma)
    db.session.commit()
    flash('Turma deletada com sucesso!', 'success')
    return redirect(url_for('main.ver_turmas'))


# --- ROTAS DE GERENCIAMENTO DE PROFESSORES ---

@bp.route('/professores', methods=['GET', 'POST'])
@login_required
@admin_required
def ver_professores():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if name and not Teacher.query.filter_by(name=name).first():
            db.session.add(Teacher(name=name))
            db.session.commit()
            flash('Professor adicionado!', 'success')
        else:
            flash('Nome inválido ou já existente.', 'danger')
        return redirect(url_for('main.ver_professores'))

    professores = db.session.query(
        Teacher.id,
        Teacher.name,
        func.group_concat(Subject.name.distinct()).label('materias')
    ).outerjoin(
        ClassOffering, Teacher.id == ClassOffering.teacher_id
    ).outerjoin(
        Subject, ClassOffering.subject_id == Subject.id
    ).group_by(Teacher.id, Teacher.name).order_by(Teacher.name).all()
    
    return render_template('professores.html', title='Professores', professores=professores)

@bp.route('/professores/editar/<int:id>', methods=['GET', 'POST'])
@login_required
@admin_required
def editar_professor(id):
    professor = db.get_or_404(Teacher, id)
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if name:
            professor.name = name
            db.session.commit()
            flash('Professor atualizado com sucesso!', 'success')
            return redirect(url_for('main.ver_professores'))
        else:
            flash('O nome não pode ser vazio.', 'danger')
            
    return render_template('editar_professor.html', title='Editar Professor', professor=professor)

@bp.route('/professores/deletar/<int:id>', methods=['POST'])
@login_required
@admin_required
def deletar_professor(id):
    professor = db.get_or_404(Teacher, id)
    db.session.delete(professor)
    db.session.commit()
    flash('Professor deletado com sucesso!', 'success')
    return redirect(url_for('main.ver_professores'))


# --- ROTAS DE GERENCIAMENTO DE USUÁRIOS ---

@bp.route('/manage-users', methods=['GET', 'POST'])
@login_required
@admin_required
def manage_users():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        role = request.form.get('role', 'user').strip()

        if not username or not email or not password:
            flash('Preencha todos os campos.', 'danger')
        elif User.query.filter_by(email=email).first():
            flash('Este e-mail já está em uso.', 'danger')
        else:
            user = User(username=username, email=email, role=role)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash('Usuário adicionado com sucesso!', 'success')
        
        return redirect(url_for('main.manage_users'))

    users = User.query.order_by(User.username).all()
    return render_template('manage_users.html', title='Gerenciar Usuários', users=users)

@bp.route('/users/delete/<int:id>', methods=['POST'])
@login_required
@admin_required
def delete_user(id):
    user_to_delete = db.get_or_404(User, id)
    if user_to_delete.id == current_user.id:
        flash('Você não pode deletar a si mesmo.', 'danger')
        return redirect(url_for('main.manage_users'))
    
    db.session.delete(user_to_delete)
    db.session.commit()
    flash('Usuário deletado com sucesso.', 'success')
    return redirect(url_for('main.manage_users'))