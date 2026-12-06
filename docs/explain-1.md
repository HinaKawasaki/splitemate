# function.py
## Func: analyze_reliability  
1. 用于分析常规小样本、偶发大样本的数据构成。  
2. 首先判断样本数量，为0报错，为1越过本函数直接返回True和提示“Warning:...”，为2不计算CV只使用极差和相对偏差判断，大于等于2则同时判断极差/相对偏差和CV。  

# manage_data.py
## DataBase Structure
1. 包含 3 张表，分别是： cells_details match_details experiments_details
