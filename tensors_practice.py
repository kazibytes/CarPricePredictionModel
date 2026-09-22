import tensorflow as tf

print(tf.__version__)

rank1_tensor = tf.constant([[1, 2, 3], [4, 5, 6], [7, 8, 9]])
rank1_tensor = tf.Variable([[1, 2, 3], [4, 5, 6], [7, 8, 9]])

print( tf.rank(rank1_tensor) )
print( tf.shape(rank1_tensor) )

martix = [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10, 11, 12], [14, 15, 16]]
tensor = tf.Variable(martix, dtype=tf.int32)
# print( tf.shape(tensor) )
print( tf.rank(tensor) )
# print( tf.rank(martix) )