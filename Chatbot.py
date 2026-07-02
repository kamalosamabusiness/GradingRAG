import streamlit as st
import pandas as pd
import ollama
import io
import re
import json
import math

st.set_page_config(page_title="AI Grading Assistant", layout="wide", page_icon="🎓")

# --- INITIALIZE SESSION STATE ---
for key in ['graded_df', 'processed_df', 'last_file_name', 'last_file_type', 'grade_components']:
    if key not in st.session_state:
        st.session_state[key] = None

if 'uploader_key' not in st.session_state:
    st.session_state.uploader_key = 0

# ==========================================
# HELPERS
# ==========================================
def safe_float(val, default=0.0):
    try:
        num = pd.to_numeric(val, errors='coerce')
        if pd.isna(num): return float(default)
        return float(num)
    except Exception:
        return float(default)

def get_pass_mark(series, pct=0.60):
    """Dynamically figures out the passing threshold based on max value and a custom percentage."""
    try:
        m = pd.to_numeric(series, errors='coerce').max()
        if pd.isna(m) or m <= 0:
            return 100.0 * pct
            
        for limit in [10, 15, 20, 25, 30, 40, 50, 100]:
            if m <= limit:
                return float(limit) * pct
                
        return float(math.ceil(m / 50.0) * 50.0) * pct
    except:
        return 100.0 * pct

def extract_json(text):
    """Robustly extracts JSON by targeting the outermost brackets."""
    clean_text = re.sub(r'^```json\s*', '', text, flags=re.IGNORECASE|re.MULTILINE)
    clean_text = re.sub(r'```\s*$', '', clean_text, flags=re.MULTILINE).strip()
    try:
        return json.loads(clean_text)
    except Exception:
        pass
    try:
        start_idx = text.find('{')
        end_idx = text.rfind('}')
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            json_str = text[start_idx:end_idx+1]
            return json.loads(json_str)
    except Exception:
        pass
    return None

def get_ollama_content(response):
    if isinstance(response, dict):
        return response.get('message', {}).get('content', '').strip()
    elif hasattr(response, 'message'):
        return response.message.content.strip()
    return str(response)

# ==========================================
# SIDEBAR: SETTINGS & CONFIGURATION
# ==========================================
with st.sidebar:
    st.header("⚙️ RAG Grading Mode")
    
    app_mode = st.radio(
        "Select Operation:",
        ["1. Grading All Mode", "2. RAG Q&A Mode"]
    )
    
    st.markdown("---")
    st.header("⚙️ Global Rules & Thresholds")
    
    default_note = "(Note: The default pass threshold is sixty percent. To change it, type your new percentage here.)"
    
    # FIX: Converted the UI text box into a hidden backend variable. 
    # It is invisible to the user but remains 100% active in the logic!
    user_rules = (
        "1. Read the System_Math_Check. If it says FAIL, mark the decision as DELETE.\n"
        "2. If the System_Math_Check says PASS, mark the decision as KEEP and write a short encouraging message.\n"
        f"{default_note}"
    )
    
    clean_rules = re.sub(r'\(Note: The default pass threshold is sixty percent.*?\)', '', user_rules, flags=re.IGNORECASE|re.DOTALL)
    global_custom_pct = 0.60
    
    pct_matches = re.findall(r'(\d+(?:\.\d+)?)%', clean_rules)
    if pct_matches:
        global_custom_pct = float(pct_matches[-1]) / 100.0
    else:
        t_match = re.findall(r'threshold.*?(\d+(?:\.\d+)?)', clean_rules.lower())
        if t_match:
            global_custom_pct = float(t_match[-1]) / 100.0

    if app_mode == "1. Grading All Mode":
        apply_deletions = st.checkbox("🗑️ Automatically Drop 'DELETE' Rows", value=True)
    else:
        st.info("Ask specific questions about individual students, subjects, or class averages.")

    st.markdown("---")
    if st.button("🔄 Reset / Clear App", use_container_width=True):
        for key in ['graded_df', 'processed_df', 'last_file_name', 'last_file_type', 'grade_components']:
            st.session_state[key] = None
        st.session_state.uploader_key += 1
        st.rerun()

# ==========================================
# MAIN PAGE: UPLOAD & SMART PARSE
# ==========================================
st.title("🎓 JIC Grading RAG")

uploaded_file = st.file_uploader("Upload Student Data (.xlsx or .csv)", type=["xlsx", "csv"], key=st.session_state.uploader_key)

if uploaded_file:
    st.session_state.last_file_type = 'csv' if uploaded_file.name.lower().endswith('.csv') else 'xlsx'

    if uploaded_file.name != st.session_state.last_file_name:
        st.session_state.graded_df = None
        st.session_state.processed_df = None
        st.session_state.grade_components = None
        st.session_state.last_file_name = uploaded_file.name

    if st.session_state.processed_df is None:
        try:
            if st.session_state.last_file_type == 'csv':
                df = pd.read_csv(uploaded_file)
            else:
                df = pd.read_excel(uploaded_file, engine='openpyxl')
        except Exception as e:
            st.error(f"Failed to read file: {e}")
            st.stop()

        df.columns = [str(col).strip() for col in df.columns]
        cols_to_drop = [col for col in df.columns if re.fullmatch(r'^(.*)\.\d+$', col) and re.fullmatch(r'^(.*)\.\d+$', col).group(1).strip().upper() in [c.upper() for c in df.columns]]
        df.drop(columns=cols_to_drop, inplace=True, errors='ignore')

        with st.spinner("AI is analyzing data structure and math requirements..."):
            col_list = df.columns.tolist()
            sample_row = df.head(1).to_dict(orient='records')[0] if not df.empty else {}
            
            mapping_prompt = (
                f"You are a strict data mapping API. Analyze this dataset.\n"
                f"Columns: {col_list}\n"
                f"Sample Row Data: {sample_row}\n\n"
                "Tasks:\n"
                "1. Identify the exact column name for the student's Name or ID ('name_col').\n"
                "2. Identify the exact column name for the Total Final Grade if it exists ('total_col'). Return null if none exists.\n"
                "3. Identify all columns representing subjects, tests, or sub-grades ('sub_grades').\n"
                "4. Determine 'calculate_total': Set to true ONLY if it makes mathematical sense to SUM the 'sub_grades'. Set to false if they are independent subjects.\n"
                "Reply EXACTLY and ONLY with this JSON structure:\n"
                "{\n"
                '  "name_col": "Exact Column Name or null",\n'
                '  "total_col": "Exact Column Name or null",\n'
                '  "sub_grades": ["Col1", "Col2"],\n'
                '  "calculate_total": true or false\n'
                "}"
            )

            try:
                map_res = ollama.chat(
                    model='qwen2.5:7b',
                    messages=[
                        {'role': 'system', 'content': 'Output valid JSON only.'},
                        {'role': 'user', 'content': mapping_prompt}
                    ],
                    format='json',
                    options={'temperature': 0.0}
                )
                
                raw_map = get_ollama_content(map_res)
                col_data = extract_json(raw_map)
                
                if not col_data or not isinstance(col_data, dict):
                    raise ValueError("LLM returned invalid JSON")
                
                rename_map = {}
                if col_data.get("name_col") in df.columns:
                    rename_map[col_data["name_col"]] = 'Name'
                if col_data.get("total_col") in df.columns:
                    rename_map[col_data["total_col"]] = 'Grade'
                
                df.rename(columns=rename_map, inplace=True)
                
                st.session_state.grade_components = [
                    c for c in col_data.get("sub_grades", []) 
                    if c in df.columns and c not in rename_map.values()
                ]
                needs_calc = col_data.get('calculate_total', False)
                
                if not st.session_state.grade_components and 'Grade' not in df.columns:
                    raise ValueError("LLM found no grade columns")

            except Exception:
                rename_map = {}
                for col in df.columns:
                    clean_col = str(col).strip().upper()
                    if clean_col in {'NAME', 'NAMES', 'STUDENT NAME', 'STUDENT ID', 'STUDENT', 'ID'}: 
                        rename_map[col] = 'Name'
                    elif clean_col in {'GRADE', 'SCORE', 'TOTAL', 'FINAL'}: 
                        rename_map[col] = 'Grade'
                df.rename(columns=rename_map, inplace=True)
                
                st.session_state.grade_components = [
                    c for c in df.columns 
                    if c not in ('Name', 'Grade') and pd.to_numeric(df[c], errors='coerce').notna().sum() > 0
                ]
                needs_calc = False

        if 'Name' not in df.columns:
            df.rename(columns={df.columns[0]: 'Name'}, inplace=True)

        valid_grade_cols = [c for c in (st.session_state.grade_components or []) if c in df.columns and c not in ('Name', 'Grade')]
        for col in valid_grade_cols:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0.0)

        # ==========================================
        # PYTHON MATH OVERRIDE
        # ==========================================
        if valid_grade_cols and 'Grade' not in df.columns:
            sample_sum = df[valid_grade_cols].iloc[0].sum()
            max_col_val = df[valid_grade_cols].max().max()
            
            if max_col_val <= 50:
                needs_calc = True
            elif sample_sum > 150 and max_col_val > 60:
                needs_calc = False 

            if needs_calc:
                df['Grade'] = df[valid_grade_cols].sum(axis=1)
                
        if 'Grade' in df.columns:
            df['Grade'] = pd.to_numeric(df['Grade'], errors='coerce').fillna(0.0)
        
        st.session_state.processed_df = df

    df = st.session_state.processed_df
    st.dataframe(df, use_container_width=True)

    # ==========================================
    # MODE 1: GRADING ALL MODE
    # ==========================================
    if app_mode == "1. Grading All Mode":
        st.markdown("---")
        if st.button("🚀 Run Batch Evaluation", type="primary", use_container_width=True):
            
            if df.empty:
                st.error("🚨 Uploaded file is empty.")
                st.stop()

            progress_bar = st.progress(0)
            status_text = st.empty()
            
            ai_thoughts = []
            ai_actions = []
            ai_feedbacks = []

            system_prompt = """You are a formatting API. You do not need to calculate anything.
Read the "System_Math_Check" field in the data. If Python says FAIL, output DELETE. If Python says PASS, output KEEP.

You MUST output ONLY a valid JSON object.
{
  "reasoning": "Quote exactly what the System_Math_Check says.",
  "decision": "Must be exactly 'KEEP' or 'DELETE'.",
  "feedback": "A short encouraging message if PASS, or mention the failed subjects/grade if FAIL."
}"""

            for i, (index, row) in enumerate(df.iterrows()):
                status_text.text(f"Evaluating {row.get('Name', 'Unknown')}... ({i + 1}/{len(df)})")

                valid_grade_cols = [c for c in (st.session_state.grade_components or []) if c in df.columns and c not in ('Name', 'Grade')]
                sub_grades = {c: safe_float(row[c]) for c in valid_grade_cols}
                
                has_total = 'Grade' in df.columns
                
                if has_total:
                    total_grade = safe_float(row['Grade'])
                    pass_mark = get_pass_mark(df['Grade'], global_custom_pct)
                    if total_grade < pass_mark:
                        math_check_string = f"FAIL - Total Grade ({total_grade}) is below passing threshold ({pass_mark})."
                    else:
                        math_check_string = "PASS - Student meets all requirements."
                else:
                    failed_subjects = [subj for subj, score in sub_grades.items() if score < get_pass_mark(df[subj], global_custom_pct)]
                    if failed_subjects:
                        math_check_string = "FAIL - Scored below passing in: " + ", ".join(failed_subjects)
                    else:
                        math_check_string = "PASS - Student meets all requirements."

                student_payload = {
                    "Student_Name": str(row.get('Name', 'Unknown')),
                    "System_Math_Check": math_check_string,
                    "Subjects": sub_grades
                }
                
                if has_total:
                    student_payload["Total_Grade"] = safe_float(row['Grade'])

                try:
                    response = ollama.chat(
                        model='qwen2.5:7b',
                        messages=[
                            {'role': 'system', 'content': system_prompt},
                            {'role': 'user', 'content': f"RULES:\n{user_rules}\n\nDATA:\n{json.dumps(student_payload)}"}
                        ],
                        format='json',
                        options={'temperature': 0.0}
                    )
                    
                    raw_text = get_ollama_content(response)
                    parsed_json = extract_json(raw_text)
                    
                    if parsed_json:
                        ai_thoughts.append(parsed_json.get("reasoning", "No reasoning provided."))
                        decision = str(parsed_json.get("decision", "KEEP")).upper()
                        ai_actions.append("DELETE" if "DELETE" in decision else "KEEP")
                        ai_feedbacks.append(str(parsed_json.get("feedback", "N/A")))
                    else:
                        ai_thoughts.append("JSON Parse Error.")
                        ai_actions.append("KEEP")
                        ai_feedbacks.append("Parse Error")

                except Exception as e:
                    ai_thoughts.append(f"API Error: {str(e)}")
                    ai_actions.append("ERROR")
                    ai_feedbacks.append("ERROR")

                progress_bar.progress((i + 1) / len(df))

            final_df = df.copy()
            final_df['AI_Reasoning'] = ai_thoughts 
            final_df['Action'] = ai_actions
            final_df['Feedback'] = ai_feedbacks

            if apply_deletions:
                final_df = final_df[final_df['Action'] != 'DELETE']

            status_text.text("✅ Evaluation Complete!")
            st.session_state.graded_df = final_df

        if st.session_state.graded_df is not None:
            st.markdown("---")
            st.subheader("Step 3: Results")
            
            display_df = st.session_state.graded_df.copy()

            def highlight_action(val):
                if val == 'DELETE': return 'background-color: rgba(255, 75, 75, 0.2); color: red; font-weight: bold;'
                if val == 'KEEP': return 'background-color: rgba(36, 209, 96, 0.2); color: green; font-weight: bold;'
                if val == 'ERROR': return 'background-color: rgba(255, 165, 0, 0.2); color: orange; font-weight: bold;'
                return ''
            
            try:
                styled_df = display_df.style.map(highlight_action, subset=['Action'])
            except AttributeError:
                styled_df = display_df.style.applymap(highlight_action, subset=['Action'])
                
            st.dataframe(styled_df, use_container_width=True)

            col1, col2 = st.columns([1, 2])
            with col1:
                if st.session_state.last_file_type == 'csv':
                    st.download_button("⬇️ Download CSV", data=display_df.to_csv(index=False).encode('utf-8'), file_name="graded_results.csv", mime="text/csv", type="primary")
                else:
                    output = io.BytesIO()
                    with pd.ExcelWriter(output, engine='openpyxl') as writer:
                        display_df.to_excel(writer, index=False)
                    output.seek(0)
                    st.download_button("⬇️ Download Excel", data=output, file_name="graded_results.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")

    # ==========================================
    # MODE 2: RAG Q&A MODE
    # ==========================================
    elif app_mode == "2. RAG Q&A Mode":
        st.markdown("---")
        st.subheader("💬 Ask AI About Your Class Data")
        
        user_query = st.text_input("Enter your question (e.g., 'What was Student 202040 score?' or 'How many people got less than 90%?'):")
        
        if st.button("Ask AI", type="primary"):
            if not user_query.strip():
                st.error("Please enter a question.")
                st.stop()

            if df.empty:
                st.error("🚨 Uploaded file is empty.")
                st.stop()

            with st.spinner("Analyzing..."):
                query_lower = user_query.lower()
                num_cols = [c for c in df.select_dtypes(include=['number']).columns if c != 'Name']

                is_fail_q = any(w in query_lower for w in ["fail", "failed", "below", "<", "less", "under"])
                is_pass_q = any(w in query_lower for w in ["pass", "passed", "above", ">=", "greater", "more"])
                is_list_q = any(w in query_lower for w in ["list", "who", "all", "show", "which", "students"])
                is_exact_q = any(w in query_lower for w in ["got", "scored", "exactly", "has", "score of", "equal"])
                is_threshold_q = any(w in query_lower for w in ["threshold", "passing", "pass mark", "limit"])

                names_in_df = df['Name'].astype(str).tolist()
                found_names = [n for n in names_in_df if n.lower() in query_lower]

                matched_subject_col = None
                for col in num_cols:
                    if col.lower() in query_lower:
                        matched_subject_col = col
                        break

                clean_query = query_lower
                if matched_subject_col:
                    clean_query = clean_query.replace(matched_subject_col.lower(), "")
                for name in found_names:
                    clean_query = clean_query.replace(name.lower(), "")
                
                query_nums = re.findall(r'\d+\.?\d*', clean_query)
                custom_val = float(query_nums[0]) if query_nums else None
                is_pct = '%' in query_lower or 'percent' in query_lower

                def get_dynamic_threshold(series, val, pct):
                    if val is None:
                        return get_pass_mark(series, global_custom_pct)
                    if pct:
                        return get_pass_mark(series, val / 100.0)
                    return float(val)

                # ── PYTHON HANDLES ALL FILTERING ──────────────────────────
                context_df = df.copy()
                filter_description = ""
                show_table_directly = False

                valid_grade_cols_m2 = [c for c in (st.session_state.grade_components or []) if c in df.columns and c not in ('Name', 'Grade')]
                cols_to_check = ['Grade'] if 'Grade' in df.columns else valid_grade_cols_m2
                if not cols_to_check:
                    cols_to_check = num_cols

                if found_names:
                    context_df = df[df['Name'].astype(str).isin(found_names)]
                    filter_description = f"student(s): {', '.join(found_names)}"

                elif matched_subject_col:
                    if is_fail_q:
                        pm = get_dynamic_threshold(df[matched_subject_col], custom_val, is_pct)
                        mask = df[matched_subject_col] < pm
                        context_df = df[mask]
                        filter_description = f"scored below {pm} in {matched_subject_col}"
                        show_table_directly = True
                    elif is_pass_q:
                        pm = get_dynamic_threshold(df[matched_subject_col], custom_val, is_pct)
                        mask = df[matched_subject_col] >= pm
                        context_df = df[mask]
                        filter_description = f"scored {pm} or above in {matched_subject_col}"
                        show_table_directly = True
                    elif custom_val is not None:
                        mask = df[matched_subject_col] == custom_val
                        context_df = df[mask]
                        filter_description = f"scored exactly {custom_val} in {matched_subject_col}"
                        show_table_directly = True
                    else:
                        context_df = df.copy()
                        filter_description = f"all scores for {matched_subject_col}"

                elif custom_val is not None:
                    if is_fail_q:
                        def check_fail(row):
                            for col in cols_to_check:
                                pm = get_dynamic_threshold(df[col], custom_val, is_pct)
                                if pd.notna(row[col]) and row[col] < pm:
                                    return True
                            return False
                        mask = df.apply(check_fail, axis=1)
                        context_df = df[mask]
                        filter_description = f"scored below {custom_val}{'%' if is_pct else ''} in evaluated requirements"
                        show_table_directly = True
                    elif is_pass_q:
                        def check_pass(row):
                            for col in cols_to_check:
                                pm = get_dynamic_threshold(df[col], custom_val, is_pct)
                                if pd.notna(row[col]) and row[col] < pm:
                                    return False
                            return True
                        mask = df.apply(check_pass, axis=1)
                        context_df = df[mask]
                        filter_description = f"scored {custom_val}{'%' if is_pct else ''} or above in evaluated requirements"
                        show_table_directly = True
                    else:
                        mask = (df[num_cols] == custom_val).any(axis=1)
                        context_df = df[mask]
                        filter_description = f"matched exact value {custom_val}"
                        show_table_directly = True

                elif is_fail_q:
                    mask = df[cols_to_check].apply(lambda col: col < get_pass_mark(col, global_custom_pct)).any(axis=1)
                    context_df = df[mask]
                    filter_description = f"failed based on {int(global_custom_pct*100)}% proportional criteria"
                    show_table_directly = True

                elif is_pass_q:
                    mask = df[cols_to_check].apply(lambda col: col >= get_pass_mark(col, global_custom_pct)).all(axis=1)
                    context_df = df[mask]
                    filter_description = f"passed based on {int(global_custom_pct*100)}% proportional criteria"
                    show_table_directly = True

                # ── ROUTE: LIST QUERY → SHOW TABLE DIRECTLY, NO AI NEEDED ──
                if is_list_q and show_table_directly:
                    st.markdown(f"**Found {len(context_df)} student(s) who {filter_description}:**")
                    if context_df.empty:
                        st.info("No students match that criteria.")
                    else:
                        display_cols = ['Name']
                        if matched_subject_col:
                            display_cols.append(matched_subject_col)
                        else:
                            display_cols += [c for c in num_cols if c in context_df.columns]
                        st.dataframe(context_df[display_cols].reset_index(drop=True), use_container_width=True)

                # ── ROUTE: SPECIFIC / REASONING QUESTION → USE AI ──────────
                else:
                    records = context_df.head(200).to_dict(orient='records')
                    json_context = json.dumps(records, indent=2)

                    if context_df.empty:
                        empty_note = "NOTE: The filtered dataset is empty because zero students matched your numerical criteria."
                    else:
                        empty_note = f"NOTE: Python has strictly filtered the data. There are EXACTLY {len(context_df)} student records provided below. If the user asks 'how many', you MUST reply with this exact number."

                    system_prompt = (
                        "You are a highly accurate data assistant. Answer based ONLY on the provided JSON dataset.\n"
                        f"{empty_note}\n"
                        f"Note: Passing threshold is dynamically calculated as {int(global_custom_pct*100)}% of the maximum possible score for that specific subject.\n"
                        "You MUST reply ONLY with a valid JSON object in this format:\n"
                        "{\n"
                        '  "thinking": "Step-by-step reasoning.",\n'
                        '  "answer": "Direct answer to the question."\n'
                        "}"
                    )
                    prompt_content = f"DATASET:\n{json_context}\n\nUSER QUESTION: {user_query}"

                    try:
                        res = ollama.chat(
                            model='qwen2.5:7b',
                            messages=[
                                {'role': 'system', 'content': system_prompt},
                                {'role': 'user', 'content': prompt_content}
                            ],
                            format='json',
                            options={'temperature': 0.0}
                        )

                        raw_text = get_ollama_content(res)
                        parsed_json = extract_json(raw_text)

                        if parsed_json:
                            with st.expander("🧠 AI Thinking Process", expanded=False):
                                st.info(parsed_json.get("thinking", "No reasoning provided."))
                            st.success(parsed_json.get("answer", "No answer could be generated."))
                        else:
                            st.error("Failed to parse AI response.")

                    except Exception as e:
                        st.error(f"Error querying AI: {e}\nEnsure Ollama is running.")