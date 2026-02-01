import os
import numpy as np
import tensorflow as tf
from tensorflow.keras.models import Model
from tensorflow.keras.layers import Input, Conv2D, MaxPooling2D, UpSampling2D, concatenate, Dropout, BatchNormalization
from tensorflow.keras.optimizers import Adam
from tensorflow.keras.callbacks import ModelCheckpoint, EarlyStopping, ReduceLROnPlateau
from tensorflow.keras.utils import to_categorical
from sklearn.model_selection import train_test_split
import nibabel as nib
import matplotlib.pyplot as plt
from tqdm import tqdm

# Set paths - modify these to match your actual paths
TRAIN_DATA_PATH = r'C:\Users\shrid\Downloads\archive (53)\BraTS2020_TrainingData\MICCAI_BraTS2020_TrainingData'
VAL_DATA_PATH = r'C:\Users\shrid\Downloads\archive (53)\BraTS2020_ValidationData\MICCAI_BraTS2020_ValidationData'

# Verify paths exist
if not os.path.exists(TRAIN_DATA_PATH):
    raise FileNotFoundError(f"Training data path not found: {TRAIN_DATA_PATH}")
if not os.path.exists(VAL_DATA_PATH):
    print(f"Warning: Validation data path not found: {VAL_DATA_PATH}")

# Parameters
IMG_SIZE = 128
BATCH_SIZE = 8
EPOCHS = 30  # Reduced for testing
NUM_CLASSES = 4  # 0: background, 1: necrotic core, 2: edema, 3: enhancing tumor

def load_nifti_file(filepath):
    """Load NIfTI file with error handling"""
    try:
        scan = nib.load(filepath)
        return scan.get_fdata()
    except Exception as e:
        print(f"Error loading {filepath}: {str(e)}")
        return None

def normalize_volume(volume):
    """Normalize volume intensities to 0-1 range"""
    volume = volume.astype(np.float32)
    min_val = np.min(volume)
    max_val = np.max(volume)
    if max_val > min_val:  # Avoid division by zero
        volume = (volume - min_val) / (max_val - min_val)
    return volume

def process_patient(patient_dir, is_training=True):
    """Process a single patient's data"""
    patient_id = os.path.basename(patient_dir)
    modalities = ['t1', 't1ce', 't2', 'flair']
    images = []
    
    # Load all modalities
    for mod in modalities:
        file_path = os.path.join(patient_dir, f'{patient_id}_{mod}.nii')
        img = load_nifti_file(file_path)
        if img is None:
            return None, None
        img = normalize_volume(img)
        images.append(img)
    
    # Stack modalities (height, width, depth, channels)
    volume = np.stack(images, axis=-1)
    
    # Load segmentation if training
    if is_training:
        seg_path = os.path.join(patient_dir, f'{patient_id}_seg.nii')
        seg = load_nifti_file(seg_path)
        if seg is not None:
            seg[seg == 4] = 3  # Convert label 4 to 3
        return volume, seg
    return volume, None

def extract_slices(volumes, masks=None, num_slices=3):
    """Extract 2D slices from 3D volumes"""
    x_slices = []
    y_slices = [] if masks is not None else None
    
    for i, volume in enumerate(volumes):
        depth = volume.shape[2]
        slice_indices = [depth//4, depth//2, 3*depth//4]  # Get 3 slices per volume
        
        for slice_idx in slice_indices:
            # Extract slice from all modalities
            slice_volume = volume[:, :, slice_idx, :]
            
            # Resize if needed
            if slice_volume.shape[0] != IMG_SIZE or slice_volume.shape[1] != IMG_SIZE:
                slice_volume = tf.image.resize(slice_volume, (IMG_SIZE, IMG_SIZE)).numpy()
            
            x_slices.append(slice_volume)
            
            if masks is not None and masks[i] is not None:
                slice_mask = masks[i][:, :, slice_idx]
                if slice_mask.shape[0] != IMG_SIZE or slice_mask.shape[1] != IMG_SIZE:
                    slice_mask = tf.image.resize(
                        np.expand_dims(slice_mask, -1), 
                        (IMG_SIZE, IMG_SIZE)
                    ).numpy()[:, :, 0]
                y_slices.append(slice_mask)
    
    if masks is not None:
        return np.array(x_slices), np.array(y_slices)
    return np.array(x_slices), None

def build_unet(input_shape=(IMG_SIZE, IMG_SIZE, 4), num_classes=NUM_CLASSES):
    """U-Net model for brain tumor segmentation"""
    inputs = Input(input_shape)
    
    # Encoder
    c1 = Conv2D(16, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(inputs)
    c1 = BatchNormalization()(c1)
    c1 = Dropout(0.1)(c1)
    c1 = Conv2D(16, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c1)
    p1 = MaxPooling2D((2, 2))(c1)
    
    c2 = Conv2D(32, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(p1)
    c2 = BatchNormalization()(c2)
    c2 = Dropout(0.1)(c2)
    c2 = Conv2D(32, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c2)
    p2 = MaxPooling2D((2, 2))(c2)
    
    c3 = Conv2D(64, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(p2)
    c3 = BatchNormalization()(c3)
    c3 = Dropout(0.2)(c3)
    c3 = Conv2D(64, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c3)
    p3 = MaxPooling2D((2, 2))(c3)
    
    c4 = Conv2D(128, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(p3)
    c4 = BatchNormalization()(c4)
    c4 = Dropout(0.2)(c4)
    c4 = Conv2D(128, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c4)
    p4 = MaxPooling2D((2, 2))(c4)
    
    # Bridge
    c5 = Conv2D(256, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(p4)
    c5 = BatchNormalization()(c5)
    c5 = Dropout(0.3)(c5)
    c5 = Conv2D(256, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c5)
    
    # Decoder
    u6 = UpSampling2D((2, 2))(c5)
    u6 = concatenate([u6, c4])
    c6 = Conv2D(128, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(u6)
    c6 = Dropout(0.2)(c6)
    c6 = Conv2D(128, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c6)
    
    u7 = UpSampling2D((2, 2))(c6)
    u7 = concatenate([u7, c3])
    c7 = Conv2D(64, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(u7)
    c7 = Dropout(0.2)(c7)
    c7 = Conv2D(64, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c7)
    
    u8 = UpSampling2D((2, 2))(c7)
    u8 = concatenate([u8, c2])
    c8 = Conv2D(32, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(u8)
    c8 = Dropout(0.1)(c8)
    c8 = Conv2D(32, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c8)
    
    u9 = UpSampling2D((2, 2))(c8)
    u9 = concatenate([u9, c1])
    c9 = Conv2D(16, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(u9)
    c9 = Dropout(0.1)(c9)
    c9 = Conv2D(16, (3, 3), activation='relu', kernel_initializer='he_normal', padding='same')(c9)
    
    outputs = Conv2D(num_classes, (1, 1), activation='softmax')(c9)
    
    return Model(inputs=[inputs], outputs=[outputs])

def dice_coef(y_true, y_pred, smooth=1e-6):
    """Dice coefficient metric"""
    y_true_f = tf.keras.backend.flatten(y_true)
    y_pred_f = tf.keras.backend.flatten(y_pred)
    intersection = tf.keras.backend.sum(y_true_f * y_pred_f)
    return (2. * intersection + smooth) / (tf.keras.backend.sum(y_true_f) + tf.keras.backend.sum(y_pred_f) + smooth)

def get_callbacks():
    """Training callbacks"""
    return [
        ModelCheckpoint('best_model.h5', monitor='val_dice_coef', mode='max', save_best_only=True),
        EarlyStopping(monitor='val_dice_coef', patience=10, mode='max'),
        ReduceLROnPlateau(monitor='val_dice_coef', factor=0.1, patience=5, min_lr=1e-6, mode='max')
    ]

def visualize_predictions(model, X, y_true, num_samples=3):
    """Visualize model predictions"""
    indices = np.random.choice(len(X), num_samples)
    plt.figure(figsize=(15, 5*num_samples))
    
    for i, idx in enumerate(indices):
        pred = model.predict(X[idx][np.newaxis, ...])
        pred_mask = np.argmax(pred, axis=-1)[0]
        true_mask = np.argmax(y_true[idx], axis=-1)
        
        plt.subplot(num_samples, 3, i*3+1)
        plt.imshow(X[idx, :, :, 3], cmap='gray')  # Show FLAIR channel
        plt.title('Input')
        plt.axis('off')
        
        plt.subplot(num_samples, 3, i*3+2)
        plt.imshow(true_mask, cmap='jet')
        plt.title('Ground Truth')
        plt.axis('off')
        
        plt.subplot(num_samples, 3, i*3+3)
        plt.imshow(pred_mask, cmap='jet')
        plt.title('Prediction')
        plt.axis('off')
    
    plt.tight_layout()
    plt.savefig('predictions.png')
    plt.show()

def main():
    # Load training data
    print("Loading training data...")
    train_patients = [os.path.join(TRAIN_DATA_PATH, d) for d in os.listdir(TRAIN_DATA_PATH) 
                     if os.path.isdir(os.path.join(TRAIN_DATA_PATH, d))]
    
    train_volumes = []
    train_masks = []
    
    for patient_dir in tqdm(train_patients, desc="Processing training patients"):
        volume, mask = process_patient(patient_dir, is_training=True)
        if volume is not None and mask is not None:
            train_volumes.append(volume)
            train_masks.append(mask)
    
    print(f"Loaded {len(train_volumes)} training cases")
    
    # Extract slices
    print("Extracting slices...")
    X_train, y_train = extract_slices(train_volumes, train_masks)
    y_train_cat = to_categorical(y_train, num_classes=NUM_CLASSES)
    
    # Split data
    X_train, X_val, y_train_cat, y_val_cat = train_test_split(
        X_train, y_train_cat, test_size=0.2, random_state=42)
    
    # Build and compile model
    print("Building model...")
    model = build_unet()
    model.compile(optimizer=Adam(1e-4),
                 loss='categorical_crossentropy',
                 metrics=['accuracy', dice_coef])
    
    # Train model
    print("Training model...")
    history = model.fit(X_train, y_train_cat,
                       batch_size=BATCH_SIZE,
                       epochs=EPOCHS,
                       validation_data=(X_val, y_val_cat),
                       callbacks=get_callbacks())
    
    # Evaluate
    model.load_weights('best_model.h5')
    results = model.evaluate(X_val, y_val_cat, batch_size=BATCH_SIZE)
    print(f"\nValidation Dice Coefficient: {results[2]:.4f}")
    
    # Visualize
    visualize_predictions(model, X_val, y_val_cat)
    
    # Save model
    model.save('brain_tumor_segmentation_model.h5')
    print("Model saved successfully")

if __name__ == "__main__":
    main()
