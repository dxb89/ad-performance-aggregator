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
write
  A README.md including:
  Setup instructions
  How to run the program
  Libraries used
  Processing time for the 1GB file
  Peak memory usage (if measured)
write Dockerfile
  Benchmark logs
revise readme.md to add instruction to run with docker as well
use make to simplify runnign with docker
i added back my aggregate function since it uses much less memory. Please write tests for it, revise it to handle edge cases and refactor for clean code
yes, explain polars choice results as well
/ponytail:ponytail-review
fix all
/ponytail:ponytail-review
fix it. Is there a better way?
commit it
is there a way to make running with python engine faster
is there a way to make running with polars using less memory?
has you tested 4MiB pieces with 1 thread?
use 4MiB pieces with 2 threads in aggregate_polars, and add the 6-process version to the Python engine, non-default. Update readme to inform these results, still default to python, non multiprocess for best memory optimization
in readme.md why python (default)    ~25.8 s (25.5–26.1 s)    ~16.8 MiB    ~13.8 MiB?
/ponytail:ponytail-review
fix all, add option for the number of cpus python-parallel
/ponytail:ponytail-review
fix it
commit it