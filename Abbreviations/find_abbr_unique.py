# This script is to print all the unique <abbr> contents and frequency.

import os
import xml.etree.ElementTree as ET
from collections import Counter

# 使用一个全局字典来存储所有文件中不同 abbr 元素的出现次数
abbr_content_counts = Counter()

def find_abbr_elements_in_xml(file_path):
    """
    解析单个 XML 文件，提取所有 <abbr> 元素的文本内容，并更新全局计数器。
    """
    global abbr_content_counts
    
    try:
        tree = ET.parse(file_path)
        root = tree.getroot()

        # 使用 XPath 查找所有 abbr 元素，忽略命名空间
        # .//{*}abbr 查找所有命名空间下的 abbr 元素
        abbr_elements = root.findall(".//{*}abbr")

        if abbr_elements:
            file_abbr_contents = []
            for elem in abbr_elements:
                # 提取元素的文本内容，并去除首尾空格/换行
                content = (elem.text or "").strip() 
                if content:
                    file_abbr_contents.append(content)
            
            # 统计当前文件中的内容，并更新全局计数器
            abbr_content_counts.update(file_abbr_contents)
            
    except ET.ParseError:
        print(f"Warning: Failed to parse {file_path}")
    except Exception as e:
        print(f"Error processing {file_path}: {e}")

def scan_directory_for_xml(root_dir):
    """
    扫描指定目录下的所有 XML 文件，并调用处理函数。
    """
    print(f"Scanning directory: {root_dir}")
    xml_found = False
    
    for dirpath, _, filenames in os.walk(root_dir):
        for filename in filenames:
            if filename.lower().endswith(".xml"):
                full_path = os.path.join(dirpath, filename)
                find_abbr_elements_in_xml(full_path)
                xml_found = True

    if not xml_found:
        print("No XML files found in the specified directory.")

def display_results(counts):
    """
    显示最终的统计结果。
    """
    if counts:
        print("\n" + "="*50)
        print("不同 <abbr> 元素内容及其出现次数统计:")
        print("="*50)
        # 按照出现次数降序排列
        sorted_counts = counts.most_common()
        
        for content, count in sorted_counts:
            # 注意：这里我们只显示文本内容，如果有属性或其他子元素，将不包含在内
            print(f"内容: '{content}' (出现次数: {count})")
        print("="*50)
        print(f"总计找到 {len(counts)} 种不同的 <abbr> 元素内容。")
    else:
        print("\n在所有扫描的 XML 文件中，没有找到任何带有文本内容的 <abbr> 元素。")


if __name__ == "__main__":
    # 请将此路径替换为你想要扫描的目录
    target_directory = "data"
    
    scan_directory_for_xml(target_directory)
    display_results(abbr_content_counts)