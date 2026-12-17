how to compute the memory a python process use in its code
with a large csv file, how to process its content row by row to minimize memory usage
if a column is an ad campaign id, how to aggregate over ad campaign id to minize memory and running time
i remember something in data engineering like spark can process data step by step with map reduce, right?
then to rank and get top results, we should use priority queue, right?
how to delete some key in dict in python with criteria
largest float number in python
output csv format for top results
how to speed up reading large dsv file in python? can we use parallel?
does it use more memory?
it assumes each row line has the same lengh, right?
usually how much faster?
is polars or duckdb just library or do I need to install its engine?
polars or duckdb is faster?
show me code with polars
what is its default number of cores
can it collect multiple top k with different criteria in one run?
what makes polars faster than multiprocessing
after collecting, can polars compute  division of a column with a column
agg.drop_nulls("cpc").top_k(10, by="cpc") seems dropping row, what if we need those rows for later other computations
how to set the number of threads for polars
polars seems to use much memory? can we config?
write code in aggregator.py for me so that I can use cli "python aggregator.py --input ad_data.csv --output results/" (use function aggregate_polars)
yes, round the columns to match
write tests for me
i removed function aggregate, please remove its tests
add .gitignore to ignore inapropriate files
commit changes for me