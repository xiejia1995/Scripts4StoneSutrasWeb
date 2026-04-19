import re

# ===================== 清理函数 =====================
def remove_all_escaped_spans(xml_content):
    """删除所有转义 span：&lt;span&gt; &lt;/span&gt; &lt;span/&gt;"""
    pattern = r'&lt;\/?span[\s\S]*?&gt;'
    return re.sub(pattern, '', xml_content)

def remove_no_mads(xml_content):
    """删除所有 NO-MADS!"""
    return xml_content.replace("NO-MADS!", "")

def replace_chinese_quote_space(xml_content):
    """“  替换为 “"""
    return xml_content.replace("“ ", "“")

def replace_dot_quote_space(xml_content):
    """新增：. ” 替换为 .”"""
    return xml_content.replace(". ”", ".”")

def replace_multiple_spaces(xml_content):
    """多个空格 → 单个空格"""
    return re.sub(r' +', ' ', xml_content)

def fix_dot_space(xml_content):
    """ . → ."""
    return xml_content.replace(" .", ".")

def fix_comma_space(xml_content):
    """ , → ,"""
    return xml_content.replace(" ,", ",")

def fix_colon_space(xml_content):
    """ : → :"""
    return xml_content.replace(" :", ":")

# ===================== 主程序 =====================
if __name__ == "__main__":
    input_file = "bibliography-table.xml"
    output_file = "bibliography-table-cleaned.xml"

    # 读取文件
    with open(input_file, "r", encoding="utf-8") as f:
        content = f.read()

    # 按顺序清理
    content = remove_all_escaped_spans(content)
    content = remove_no_mads(content)
    content = replace_chinese_quote_space(content)
    content = replace_dot_quote_space(content) 
    content = replace_multiple_spaces(content)
    content = fix_dot_space(content)
    content = fix_comma_space(content)
    content = fix_colon_space(content)

    # 保存
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(content)

    print("✅ 全部处理完成！")