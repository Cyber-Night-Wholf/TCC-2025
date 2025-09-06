import random
from app import db
from app.models import Teacher, Availability, Subject, SchoolClass, ScheduledClass, ClassOffering

def get_all_class_offerings():
    """Busca todas as ofertas de aulas do modelo de ligação."""
    # Ordena para que matérias com mais aulas sejam alocadas primeiro (heurística)
    return ClassOffering.query.order_by(ClassOffering.num_periods.desc()).all()

def generate_schedule():
    """
    Algoritmo principal que aloca as aulas nos horários disponíveis.
    """
    # 1. Limpa o horário antigo
    try:
        db.session.query(ScheduledClass).delete()
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise e

    # 2. Pega todas as aulas que precisam ser alocadas
    lessons_to_schedule = get_all_class_offerings()
    
    if not lessons_to_schedule:
        raise ValueError("Não há aulas para agendar. Verifique a importação do quadro de aulas.")

    # 3. Dicionários para rastrear o que já foi ocupado
    occupied_slots_class = {}  # {(id_turma, dia, turno, aula): True}
    occupied_slots_teacher = {} # {(id_prof, dia, turno, aula): True}
    
    unassigned_lessons = []

    # 4. Loop principal de alocação
    for offering in lessons_to_schedule:
        teacher = offering.teacher
        if not teacher:
            unassigned_lessons.append(f"Professor não encontrado para a oferta da matéria '{offering.subject.name}'.")
            continue

        availabilities = list(teacher.availabilities)
        random.shuffle(availabilities) # Randomiza para evitar vício no agendamento
        
        assigned_periods = 0
        for avail in availabilities:
            if assigned_periods >= offering.num_periods:
                break

            slot_key_class = (offering.school_class_id, avail.day_of_week, avail.shift, avail.period)
            slot_key_teacher = (offering.teacher_id, avail.day_of_week, avail.shift, avail.period)
            
            # Verifica se o slot está livre para a turma E para o professor
            if slot_key_class not in occupied_slots_class and slot_key_teacher not in occupied_slots_teacher:
                new_scheduled_class = ScheduledClass(
                    school_class_id=offering.school_class_id,
                    subject_id=offering.subject_id,
                    teacher_id=offering.teacher_id,
                    day_of_week=avail.day_of_week,
                    shift=avail.shift,
                    period=avail.period
                )
                db.session.add(new_scheduled_class)
                
                occupied_slots_class[slot_key_class] = True
                occupied_slots_teacher[slot_key_teacher] = True
                
                assigned_periods += 1

        if assigned_periods < offering.num_periods:
            unassigned_lessons.append(
                f"Não foi possível alocar {offering.num_periods - assigned_periods} de {offering.num_periods} aulas de "
                f"'{offering.subject.name}' para '{teacher.name}' "
                f"na turma '{offering.school_class.name}'."
            )

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise e
        
    return unassigned_lessons